"""Best-effort recording and rich reconstruction for per-capture diagnostic logs."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import inspect
import json
import os
from typing import Any, get_args

import aiosqlite
import structlog

from app.config import settings
from app.database import get_db
from app.models.capture_diagnostics import (
    CAPTURE_DIAGNOSTIC_LOG_SCHEMA_VERSION,
    CaptureDiagnosticKind,
    CaptureDiagnosticLogResponse,
    CaptureDiagnosticStage,
    CaptureDiagnosticStep,
    CaptureDiagnosticStepStatus,
    CaptureDiagnosticSummary,
    RecentCaptureDiagnosticItem,
    RecentCaptureDiagnosticsResponse,
)
from app.models.garden import GardenAutomaticCheck, GardenIdentification
from app.models.garden_media import KeptMediaRecord
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.repositories.capture_diagnostics_repository import (
    DEFAULT_RETENTION_DAYS,
    CaptureDiagnosticsRepository,
)
from app.repositories.detection_repository import Detection, DetectionRepository
from app.repositories.garden_repository import GardenCapture, GardenRepository
from app.services.archive_service import archive_service
from app.services.capture_diagnostics_sanitizer import (
    MAX_STEP_SUMMARY_CHARS,
    MAX_STEP_TITLE_CHARS,
    format_utc_z,
    merge_diagnostic_steps,
    sanitize_diagnostic_payload,
    sanitize_diagnostic_text,
    serialize_bounded_step_data,
)
from app.services.garden_automatic_policy import (
    AUTO_NAMING_MIN_LONG_EDGE,
    effective_crop_long_edge,
)
from app.services.media_cache import media_cache
from app.utils.canonical_species import UNKNOWN_BIRD_DISPLAY_LABEL, user_facing_species_label
from app.utils.diagnostic_redaction import configured_secrets

log = structlog.get_logger()

_VALID_STAGES = frozenset(get_args(CaptureDiagnosticStage))
_VALID_STATUSES = frozenset(get_args(CaptureDiagnosticStepStatus))


def _app_version() -> str:
    return os.environ.get("APP_VERSION") or "unknown"


def _safe_secrets() -> tuple[str, ...]:
    try:
        return configured_secrets()
    except Exception:
        return ()


def _normalize_stage(stage: str) -> CaptureDiagnosticStage:
    return stage if stage in _VALID_STAGES else "policy"  # type: ignore[return-value]


def _normalize_status(status: str) -> CaptureDiagnosticStepStatus:
    return status if status in _VALID_STATUSES else "info"  # type: ignore[return-value]


def _prepare_step_record(
    *,
    stage: CaptureDiagnosticStage,
    status: CaptureDiagnosticStepStatus,
    title: str,
    summary: str | None = None,
    duration_ms: float | None = None,
    data: dict[str, Any] | None = None,
    recorded_at: datetime | str | None = None,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    clean_title = sanitize_diagnostic_text(str(title or stage), secrets=secrets, max_length=MAX_STEP_TITLE_CHARS)
    clean_summary = (
        sanitize_diagnostic_text(str(summary), secrets=secrets, max_length=MAX_STEP_SUMMARY_CHARS)
        if summary is not None and str(summary).strip()
        else None
    )
    return {
        "stage": _normalize_stage(stage),
        "status": _normalize_status(status),
        "title": clean_title,
        "summary": clean_summary,
        "duration_ms": duration_ms,
        "data_json": serialize_bounded_step_data(data, secrets=secrets),
        "recorded_at": format_utc_z(recorded_at),
    }


def _sanitize_step_model(raw: dict[str, Any], secrets: Sequence[str]) -> CaptureDiagnosticStep:
    data = sanitize_diagnostic_payload(raw.get("data") or {}, secrets=secrets)
    if not isinstance(data, dict):
        data = {}
    duration = raw.get("duration_ms")
    if duration is not None:
        try:
            duration = max(0.0, float(duration))
        except (TypeError, ValueError):
            duration = None
    summary = raw.get("summary")
    return CaptureDiagnosticStep(
        id=str(raw.get("id") or "step"),
        timestamp=format_utc_z(raw.get("timestamp")),
        stage=_normalize_stage(str(raw.get("stage") or "policy")),
        title=sanitize_diagnostic_text(
            str(raw.get("title") or "Step"), secrets=secrets, max_length=MAX_STEP_TITLE_CHARS
        ),
        status=_normalize_status(str(raw.get("status") or "info")),
        summary=(
            sanitize_diagnostic_text(str(summary), secrets=secrets, max_length=MAX_STEP_SUMMARY_CHARS)
            if summary is not None and str(summary).strip()
            else None
        ),
        duration_ms=duration,
        data=data,
    )


def _compute_effective_crop_long_edge_px(
    box: tuple[float, float, float, float] | list[float] | None,
    frame_size: tuple[int, int] | list[int] | None,
) -> float | None:
    if not box or not frame_size or len(box) != 4 or len(frame_size) != 2:
        return None
    try:
        box_tuple = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
        frame_tuple = (int(frame_size[0]), int(frame_size[1]))
        return round(effective_crop_long_edge(box_tuple, frame_tuple), 1)
    except (TypeError, ValueError):
        return None


def _extract_recorded_frame_size(recorded_steps: Sequence[CaptureDiagnosticStep]) -> tuple[int, int] | None:
    for step in recorded_steps:
        raw = step.data.get("frame_size")
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            try:
                width, height = int(raw[0]), int(raw[1])
                if width > 0 and height > 0:
                    return (width, height)
            except (TypeError, ValueError):
                continue
    return None


def _bird_outcome_from_fields(
    *,
    is_hidden: bool,
    manual_tagged: bool,
    display_name: str | None,
    category_name: str | None,
) -> str:
    if is_hidden:
        return "hidden"
    if manual_tagged:
        return "manual_confirmed"
    label = user_facing_species_label(display_name, raw_label=category_name)
    if label == UNKNOWN_BIRD_DISPLAY_LABEL:
        return "unknown_bird"
    return "identified"


def _bird_outcome(detection: Detection) -> str:
    return _bird_outcome_from_fields(
        is_hidden=bool(detection.is_hidden),
        manual_tagged=bool(detection.manual_tagged),
        display_name=detection.display_name,
        category_name=detection.category_name,
    )


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _utc_datetime(iso_z: str) -> datetime:
    try:
        normalized = iso_z[:-1] + "+00:00" if iso_z.endswith("Z") else iso_z
        return datetime.fromisoformat(normalized).astimezone(timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _bird_video_step_status(detection: Detection) -> CaptureDiagnosticStepStatus:
    status = str(detection.video_classification_status or "").strip().lower()
    if detection.video_result_blocked:
        return "veto"
    if status == "completed":
        return "ok"
    if status == "failed":
        return "error"
    if status in {"skipped", "cancelled"}:
        return "skipped"
    return "info"


def _build_bird_reconstructed_steps(
    detection: Detection,
    *,
    snapshot_reading: Any | None,
    snapshot_candidates: list[dict[str, Any]],
    video_top_frames: list[dict[str, Any]],
    audio_nearby: list[dict[str, Any]],
    audio_suppressed: int,
    has_snapshot: bool,
    has_clip: bool,
    has_recording_clip: bool,
    snapshot_metadata: dict[str, Any] | None,
    favorite_archive: dict[str, Any] | None,
) -> list[CaptureDiagnosticStep]:
    observed_iso = format_utc_z(detection.detection_time)
    steps: list[CaptureDiagnosticStep] = []

    frigate_status_val = str(detection.frigate_status or "present")
    steps.append(
        CaptureDiagnosticStep(
            id="reconstructed:frigate",
            timestamp=observed_iso,
            stage="frigate",
            title="Frigate detection received",
            status="ok" if frigate_status_val == "present" else "fallback",
            summary=f"Camera {detection.camera_name}; Frigate status {frigate_status_val}",
            data={
                "camera": detection.camera_name,
                "frigate_score": detection.frigate_score,
                "sub_label": detection.sub_label,
                "frigate_status": frigate_status_val,
                "frigate_last_error": detection.frigate_last_error,
            },
        )
    )

    input_evidence = (
        detection.classification_input.model_dump(mode="json") if detection.classification_input is not None else None
    )
    media_source = (
        (input_evidence or {}).get("source")
        or (snapshot_metadata or {}).get("source")
        or ("frigate_snapshot" if has_snapshot else "unavailable")
    )
    steps.append(
        CaptureDiagnosticStep(
            id="reconstructed:media",
            timestamp=observed_iso,
            stage="media",
            title="Snapshot and media acquisition",
            status="ok" if has_snapshot else "fallback",
            summary=f"Source {media_source}; {len(snapshot_candidates)} snapshot candidate(s)",
            data={
                "source": media_source,
                "has_snapshot": has_snapshot,
                "has_clip": has_clip,
                "has_recording_clip": has_recording_clip,
                "snapshot_candidates_count": len(snapshot_candidates),
                "classification_input": input_evidence,
            },
        )
    )

    initial_label = snapshot_reading.label if snapshot_reading is not None else detection.category_name
    initial_score = snapshot_reading.score if snapshot_reading is not None else detection.score
    label_source = snapshot_reading.label_source if snapshot_reading is not None else None
    cls_status: CaptureDiagnosticStepStatus = "fallback" if label_source == "frigate_sublabel" else "ok"
    steps.append(
        CaptureDiagnosticStep(
            id="reconstructed:classification",
            timestamp=observed_iso,
            stage="classification",
            title="Snapshot classification",
            status=cls_status,
            summary=(
                f"{detection.display_name or initial_label} ({round(float(initial_score) * 100, 1)}%)"
                if initial_score is not None
                else str(detection.display_name or initial_label)
            ),
            data={
                "display_name": detection.display_name,
                "scientific_name": detection.scientific_name,
                "initial_label": initial_label,
                "initial_score": initial_score,
                "score": detection.score,
                "model_id": detection.classification_model_id,
                "label_source": label_source,
            },
        )
    )

    if detection.audio_confirmed or detection.audio_species or audio_nearby or audio_suppressed > 0:
        audio_status: CaptureDiagnosticStepStatus = (
            "ok" if detection.audio_confirmed else ("info" if (detection.audio_species or audio_nearby) else "skipped")
        )
        audio_summary = (
            f"Audio confirmed {detection.audio_species}"
            if detection.audio_confirmed and detection.audio_species
            else (
                f"Also heard {detection.audio_species}"
                if detection.audio_species
                else f"{len(audio_nearby)} nearby audio detection(s), {audio_suppressed} excluded by mapping"
            )
        )
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:audio",
                timestamp=observed_iso,
                stage="audio",
                title="BirdNET audio correlation",
                status=audio_status,
                summary=audio_summary,
                data={
                    "audio_confirmed": bool(detection.audio_confirmed),
                    "audio_species": detection.audio_species,
                    "audio_score": detection.audio_score,
                    "nearby_count": len(audio_nearby),
                    "suppressed_count": audio_suppressed,
                },
            )
        )

    if (
        detection.video_classification_status
        or detection.video_classification_label
        or detection.video_classification_error
    ):
        video_ts = (
            format_utc_z(detection.video_classification_timestamp)
            if detection.video_classification_timestamp
            else observed_iso
        )
        video_summary_parts = [f"Status {detection.video_classification_status or 'unknown'}"]
        if detection.video_classification_label:
            score_txt = (
                f" ({round(float(detection.video_classification_score) * 100, 1)}%)"
                if detection.video_classification_score is not None
                else ""
            )
            video_summary_parts.append(f"{detection.video_classification_label}{score_txt}")
        if detection.video_classification_error:
            video_summary_parts.append(f"error: {detection.video_classification_error}")
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:video",
                timestamp=video_ts,
                stage="video",
                title="Video classification",
                status=_bird_video_step_status(detection),
                summary="; ".join(video_summary_parts),
                data={
                    "status": detection.video_classification_status,
                    "label": detection.video_classification_label,
                    "score": detection.video_classification_score,
                    "provider": detection.video_classification_provider,
                    "backend": detection.video_classification_backend,
                    "model_id": detection.video_classification_model_id,
                    "input_source": detection.video_classification_input_source,
                    "error": detection.video_classification_error,
                    "reading_agreement": detection.reading_agreement,
                    "video_result_blocked": bool(detection.video_result_blocked),
                    "top_frames_count": len(video_top_frames),
                    "diagnostics": detection.video_classification_diagnostics,
                },
            )
        )

    if detection.notified_at is not None:
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:notification",
                timestamp=format_utc_z(detection.notified_at),
                stage="notification",
                title="Notification dispatched",
                status="ok",
                summary=f"Notified for {detection.display_name}",
                data={"notified_at": format_utc_z(detection.notified_at)},
            )
        )

    if detection.manual_tagged or detection.is_hidden or detection.is_favorite:
        actions: list[str] = []
        if detection.manual_tagged:
            actions.append("manually confirmed/renamed")
        if detection.is_favorite:
            actions.append("favorited")
        if detection.is_hidden:
            actions.append("hidden")
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:owner_action",
                timestamp=observed_iso,
                stage="owner_action",
                title="Owner decision recorded",
                status="info",
                summary=", ".join(actions).capitalize(),
                data={
                    "manual_tagged": bool(detection.manual_tagged),
                    "is_hidden": bool(detection.is_hidden),
                    "is_favorite": bool(detection.is_favorite),
                },
            )
        )

    steps.append(
        CaptureDiagnosticStep(
            id="reconstructed:storage",
            timestamp=observed_iso,
            stage="storage",
            title="Local storage and archive state",
            status="ok" if (has_snapshot or has_clip) else "info",
            summary=f"Snapshot {'cached' if has_snapshot else 'missing'}, clip {'cached' if has_clip else 'missing'}",
            data={
                "has_snapshot": has_snapshot,
                "has_clip": has_clip,
                "has_recording_clip": has_recording_clip,
                "archive_state": detection.archive_state,
                "favorite_archive": favorite_archive,
            },
        )
    )
    return steps


def _garden_auto_check_status(check: GardenAutomaticCheck) -> CaptureDiagnosticStepStatus:
    if check.outcome == "unavailable":
        return "error"
    if check.execution and check.execution.fallback_reason:
        return "fallback"
    if check.decision_reason in {"crop_too_small", "below_threshold", "bird_camera", "wild_bird"}:
        return "veto"
    if check.outcome in {"non_animal", "bird"}:
        return "veto"
    return "ok"


def _garden_kept_media_status(kept: KeptMediaRecord) -> CaptureDiagnosticStepStatus:
    if kept.photo_state == "changed":
        return "error"
    if kept.photo_state == "kept" and (kept.clip_state in (None, "kept")):
        return "ok"
    if kept.photo_state == "retry" or kept.clip_state == "retry":
        return "info"
    return "skipped"


def _build_garden_reconstructed_steps(
    capture: GardenCapture,
    *,
    kept_media: KeptMediaRecord | None,
    effective_long_edge_px: float | None,
    frame_size: tuple[int, int] | None,
) -> list[CaptureDiagnosticStep]:
    observed_iso = format_utc_z(capture.observed_at)
    steps: list[CaptureDiagnosticStep] = []

    if capture.motion_source is not None:
        ms = capture.motion_source
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:trigger",
                timestamp=observed_iso,
                stage="trigger",
                title="Motion recording scan detected animal candidate",
                status="ok",
                summary=f"Camera {capture.camera}; detector score {round(ms.detector_score * 100, 1)}%",
                data={
                    "source_kind": "motion",
                    "camera": ms.camera,
                    "detector_score": ms.detector_score,
                    "animal_confidence": ms.animal_confidence,
                    "clip_start": ms.clip_start,
                    "clip_end": ms.clip_end,
                    "frame_index": ms.frame_index,
                    "frame_offset": ms.frame_offset,
                    "box_xywh": list(ms.box_xywh),
                },
            )
        )
    elif capture.domestic_route is not None:
        route = capture.domestic_route
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:trigger",
                timestamp=format_utc_z(route.routed_at, fallback=datetime.now(timezone.utc)),
                stage="trigger",
                title="Domestic bird routed to Garden",
                status="ok",
                summary=f"{route.source_label} routed via {route.origin}",
                data=route.model_dump(mode="json"),
            )
        )
    else:
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:trigger",
                timestamp=observed_iso,
                stage="trigger",
                title="Frigate Garden capture recorded",
                status="ok",
                summary=f"Camera {capture.camera}; label {capture.label}",
                data={
                    "source_kind": "frigate",
                    "camera": capture.camera,
                    "label": capture.label,
                    "frigate_event": capture.frigate_event,
                    "has_snapshot": capture.has_snapshot,
                },
            )
        )

    box_xywh = (
        (capture.automatic_check.box_xywh if capture.automatic_check else None)
        or (capture.crop.box_xywh if capture.crop else None)
        or (capture.identification.box_xywh if capture.identification else None)
        or (capture.motion_source.box_xywh if capture.motion_source else None)
    )
    if capture.crop is not None or (box_xywh is not None and effective_long_edge_px is not None):
        crop_vetoed = bool(capture.automatic_check and capture.automatic_check.decision_reason == "crop_too_small")
        crop_data: dict[str, Any] = {
            "box_xywh": list(box_xywh) if box_xywh else None,
            "frame_size": list(frame_size) if frame_size else None,
            "effective_crop_long_edge_px": effective_long_edge_px,
            "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
            "meets_auto_naming_floor": (
                effective_long_edge_px >= AUTO_NAMING_MIN_LONG_EDGE if effective_long_edge_px is not None else None
            ),
        }
        if capture.crop is not None:
            crop_data["source_kind"] = capture.crop.source_kind
            crop_data["image_size"] = list(capture.crop.image_size)
        crop_summary = (
            f"Effective crop long edge {effective_long_edge_px} px (minimum {AUTO_NAMING_MIN_LONG_EDGE} px)"
            if effective_long_edge_px is not None
            else f"Saved {capture.crop.image_size[0]}x{capture.crop.image_size[1]} preview crop"
            if capture.crop is not None
            else "Tracked crop geometry recorded"
        )
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:crop",
                timestamp=observed_iso,
                stage="crop",
                title="Crop geometry and detail check",
                status="veto" if crop_vetoed else "ok",
                summary=crop_summary,
                data=crop_data,
            )
        )

    if capture.automatic_check is not None:
        check = capture.automatic_check
        check_data: dict[str, Any] = {
            "outcome": check.outcome,
            "decision_reason": check.decision_reason,
            "policy_version": check.policy_version,
            "variant": check.variant,
            "naming_score": check.naming_score,
            "naming_threshold": check.naming_threshold,
            "domestic_candidate": check.domestic_candidate,
            "devices": list(check.devices),
            "mass": check.mass.model_dump(mode="json") if check.mass else None,
            "box_xywh": list(check.box_xywh) if check.box_xywh else None,
            "effective_crop_long_edge_px": effective_long_edge_px,
            "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
        }
        if check.execution is not None:
            check_data["execution"] = check.execution.model_dump(mode="json")
        reason_part = f" ({check.decision_reason})" if check.decision_reason else ""
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:classification",
                timestamp=format_utc_z(check.checked_at),
                stage="classification",
                title=f"Automatic SpeciesNet {check.variant or 'check'}",
                status=_garden_auto_check_status(check),
                summary=f"Outcome {check.outcome}{reason_part}",
                data=check_data,
            )
        )

    if capture.identification is not None:
        ident: GardenIdentification = capture.identification
        ident_long_edge = _compute_effective_crop_long_edge_px(ident.box_xywh, ident.frame_size)
        ident_status: CaptureDiagnosticStepStatus = (
            "ok" if ident.outcome == "suggestion" and ident.review != "dismissed" else "info"
        )
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:policy",
                timestamp=format_utc_z(ident.identified_at),
                stage="policy" if capture.automatic_check is not None else "classification",
                title="Garden species naming",
                status=ident_status,
                summary=(
                    f"{ident.name} ({round(float(ident.score) * 100, 1)}%)"
                    if ident.name and ident.score is not None
                    else f"{ident.outcome}: {ident.reason}"
                ),
                data={
                    "outcome": ident.outcome,
                    "reason": ident.reason,
                    "automatic": ident.automatic,
                    "review": ident.review,
                    "name": ident.name,
                    "rank": ident.rank,
                    "score": ident.score,
                    "country": ident.country,
                    "geofenced": ident.geofenced,
                    "variant": ident.variant,
                    "provider": ident.provider,
                    "devices": list(ident.devices),
                    "input_kind": ident.input_kind,
                    "frame_size": list(ident.frame_size),
                    "box_xywh": list(ident.box_xywh) if ident.box_xywh else None,
                    "effective_crop_long_edge_px": ident_long_edge,
                    "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
                },
            )
        )

    if kept_media is not None:
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:media",
                timestamp=observed_iso,
                stage="media",
                title="Garden kept media",
                status=_garden_kept_media_status(kept_media),
                summary=f"Photo {kept_media.photo_state}; clip {kept_media.clip_state or 'not_requested'}",
                data={
                    "photo_state": kept_media.photo_state,
                    "photo_source": kept_media.photo_source,
                    "photo_bytes": kept_media.photo_bytes,
                    "clip_state": kept_media.clip_state,
                    "clip_bytes": kept_media.clip_bytes,
                    "source_start": kept_media.source_start,
                    "source_end": kept_media.source_end,
                    "retry_after": kept_media.retry_after,
                },
            )
        )

    if capture.owner_identification is not None or capture.reviewed_at is not None or capture.automation_overridden:
        owner_ts = (
            format_utc_z(capture.owner_identification.changed_at)
            if capture.owner_identification is not None
            else (format_utc_z(capture.reviewed_at) if capture.reviewed_at else observed_iso)
        )
        owner_summary_parts = [f"Status {capture.status}"]
        if capture.owner_identification is not None:
            owner_summary_parts.append(f"named {capture.owner_identification.name}")
        elif capture.automation_overridden:
            owner_summary_parts.append("owner override")
        steps.append(
            CaptureDiagnosticStep(
                id="reconstructed:owner_action",
                timestamp=owner_ts,
                stage="owner_action",
                title="Owner review",
                status="ok",
                summary="; ".join(owner_summary_parts),
                data={
                    "status": capture.status,
                    "reviewed_at": format_utc_z(capture.reviewed_at) if capture.reviewed_at else None,
                    "automation_overridden": capture.automation_overridden,
                    "owner_identification": (
                        capture.owner_identification.model_dump(mode="json")
                        if capture.owner_identification is not None
                        else None
                    ),
                },
            )
        )

    return steps


class CaptureDiagnosticsService:
    """Best-effort recording and rich owner-only retrieval of per-capture diagnostics."""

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
        data: dict[str, Any] | None = None,
        recorded_at: datetime | str | None = None,
        db: aiosqlite.Connection | None = None,
    ) -> bool:
        """Record one bounded, sanitized step without ever raising into caller pipelines."""
        return (
            await self.record_steps(
                capture_kind,
                capture_id,
                [
                    {
                        "stage": stage,
                        "status": status,
                        "title": title,
                        "summary": summary,
                        "duration_ms": duration_ms,
                        "data": data,
                        "recorded_at": recorded_at,
                    }
                ],
                db=db,
            )
            > 0
        )

    async def record_steps(
        self,
        capture_kind: CaptureDiagnosticKind,
        capture_id: str,
        steps: Sequence[dict[str, Any]],
        *,
        db: aiosqlite.Connection | None = None,
    ) -> int:
        """Record multiple bounded, sanitized steps in a single transaction, never raising."""
        if not capture_id or not steps:
            return 0
        try:
            secrets = _safe_secrets()
            prepared = [
                _prepare_step_record(
                    stage=item["stage"],
                    status=item["status"],
                    title=item["title"],
                    summary=item.get("summary"),
                    duration_ms=item.get("duration_ms"),
                    data=item.get("data"),
                    recorded_at=item.get("recorded_at"),
                    secrets=secrets,
                )
                for item in steps
            ]
            if db is not None:
                return await CaptureDiagnosticsRepository(db).record_steps(
                    capture_kind, capture_id, prepared, commit=True
                )
            async with get_db() as conn:
                return await CaptureDiagnosticsRepository(conn).record_steps(
                    capture_kind, capture_id, prepared, commit=True
                )
        except Exception as exc:
            log.warning(
                "capture_diagnostic_record_failed",
                capture_kind=capture_kind,
                capture_id=capture_id,
                error_type=type(exc).__name__,
            )
            return 0

    async def prune_older_than(self, days: int = DEFAULT_RETENTION_DAYS, *, now: datetime | None = None) -> int:
        """Delete diagnostic trace rows older than ``days`` days; never raises."""
        try:
            async with get_db() as db:
                return await CaptureDiagnosticsRepository(db).prune_older_than(days=days, now=now, commit=True)
        except Exception as exc:
            log.warning("capture_diagnostic_prune_failed", days=days, error_type=type(exc).__name__)
            return 0

    async def list_recent_captures(
        self,
        *,
        limit: int = 25,
        kind: CaptureDiagnosticKind | None = None,
    ) -> RecentCaptureDiagnosticsResponse:
        """Return bounded recent bird and/or Garden captures enriched with trace summaries.

        Queries ``detections`` and ``garden_captures`` directly (never solely from
        ``capture_diagnostic_traces``), performs zero filesystem/media checks and
        zero upstream Frigate requests, excludes blocked Garden captures and orphan
        traces, and includes soft-hidden birds with ``outcome="hidden"`` because this
        endpoint is strictly owner-only diagnostics.
        """
        bounded_limit = max(1, min(100, int(limit)))
        secrets = _safe_secrets()

        async with get_db() as db:
            repo = CaptureDiagnosticsRepository(db)
            bird_rows = await repo.list_recent_bird_candidates(bounded_limit) if kind in (None, "bird") else []
            garden_rows = await repo.list_recent_garden_candidates(bounded_limit) if kind in (None, "garden") else []
            trace_map = await repo.summarize_traces_for_captures(
                bird_ids=[row["capture_id"] for row in bird_rows],
                garden_ids=[row["capture_id"] for row in garden_rows],
            )

        items: list[RecentCaptureDiagnosticItem] = []

        for row in bird_rows:
            cid = row["capture_id"]
            trace = trace_map.get(("bird", cid)) or {}
            recorded_count = int(trace.get("recorded_steps_count") or 0)
            video_status = str(row.get("video_classification_status") or "").strip().lower()
            video_blocked = bool(row.get("video_result_blocked"))
            raw_decision = (
                "video_result_blocked"
                if video_blocked
                else (row.get("video_classification_error") or row.get("reading_agreement"))
            )
            display_name = row.get("display_name")
            scientific_name = row.get("scientific_name")
            has_issues = bool(trace.get("has_trace_issue")) or video_status == "failed"
            items.append(
                RecentCaptureDiagnosticItem(
                    capture_kind="bird",
                    capture_id=cid,
                    observed_at=format_utc_z(row.get("observed_at")),
                    camera=sanitize_diagnostic_text(str(row.get("camera") or ""), secrets=secrets, max_length=128),
                    display_name=(
                        sanitize_diagnostic_text(str(display_name), secrets=secrets, max_length=256)
                        if display_name
                        else None
                    ),
                    scientific_name=(
                        sanitize_diagnostic_text(str(scientific_name), secrets=secrets, max_length=256)
                        if scientific_name
                        else None
                    ),
                    outcome=_bird_outcome_from_fields(
                        is_hidden=bool(row.get("is_hidden")),
                        manual_tagged=bool(row.get("manual_tagged")),
                        display_name=display_name,
                        category_name=row.get("category_name"),
                    ),
                    score=row.get("score"),
                    decision_reason=(
                        sanitize_diagnostic_text(str(raw_decision), secrets=secrets, max_length=256)
                        if raw_decision
                        else None
                    ),
                    has_recorded_steps=recorded_count > 0,
                    recorded_steps_count=recorded_count,
                    has_issues=has_issues,
                    last_recorded_at=trace.get("last_recorded_at"),
                )
            )

        for row in garden_rows:
            cid = row["capture_id"]
            trace = trace_map.get(("garden", cid)) or {}
            recorded_count = int(trace.get("recorded_steps_count") or 0)
            ident = _parse_json_dict(row.get("identification_json"))
            motion = _parse_json_dict(row.get("motion_source_json"))
            auto_check = _parse_json_dict(row.get("automatic_check_json"))
            owner_ident = _parse_json_dict(row.get("owner_identification_json"))
            domestic_route = _parse_json_dict(row.get("domestic_route_json"))

            active_ident = ident if ident and ident.get("review") != "dismissed" else {}
            display_name = (
                owner_ident.get("name")
                or active_ident.get("name")
                or domestic_route.get("source_label")
                or row.get("label")
            )
            scientific_name = owner_ident.get("scientific_name") or domestic_route.get("source_scientific_name")

            score: float | None = None
            for candidate_score in (
                active_ident.get("score"),
                auto_check.get("naming_score"),
                motion.get("detector_score"),
                domestic_route.get("source_score"),
            ):
                if candidate_score is not None:
                    try:
                        score = float(candidate_score)
                        break
                    except (TypeError, ValueError):
                        continue

            raw_decision = auto_check.get("decision_reason") or ident.get("reason")
            outcome = str(row.get("status") or "")
            auto_outcome = str(auto_check.get("outcome") or "")
            auto_execution = auto_check.get("execution")
            has_execution_fallback = isinstance(auto_execution, dict) and bool(auto_execution.get("fallback_reason"))
            has_issues = (
                bool(trace.get("has_trace_issue"))
                or outcome == "unavailable"
                or auto_outcome == "unavailable"
                or has_execution_fallback
            )
            items.append(
                RecentCaptureDiagnosticItem(
                    capture_kind="garden",
                    capture_id=cid,
                    observed_at=format_utc_z(row.get("observed_at")),
                    camera=sanitize_diagnostic_text(str(row.get("camera") or ""), secrets=secrets, max_length=128),
                    display_name=(
                        sanitize_diagnostic_text(str(display_name), secrets=secrets, max_length=256)
                        if display_name
                        else None
                    ),
                    scientific_name=(
                        sanitize_diagnostic_text(str(scientific_name), secrets=secrets, max_length=256)
                        if scientific_name
                        else None
                    ),
                    outcome=outcome,
                    score=score,
                    decision_reason=(
                        sanitize_diagnostic_text(str(raw_decision), secrets=secrets, max_length=256)
                        if raw_decision
                        else None
                    ),
                    has_recorded_steps=recorded_count > 0,
                    recorded_steps_count=recorded_count,
                    has_issues=has_issues,
                    last_recorded_at=trace.get("last_recorded_at"),
                )
            )

        # Deterministic sort: (observed_at_utc DESC, capture_kind ASC, capture_id DESC)
        items.sort(key=lambda item: item.capture_id, reverse=True)
        items.sort(key=lambda item: item.capture_kind)
        items.sort(key=lambda item: _utc_datetime(item.observed_at), reverse=True)

        return RecentCaptureDiagnosticsResponse(
            generated_at=format_utc_z(datetime.now(timezone.utc)),
            items=items[:bounded_limit],
        )

    async def get_bird_diagnostics(self, event_id: str) -> CaptureDiagnosticLogResponse | None:
        """Assemble the full sanitized diagnostic log for a bird detection, or None if missing."""
        clean_event_id = str(event_id or "").strip()
        if not clean_event_id:
            return None

        async with get_db() as db:
            det_repo = DetectionRepository(db)
            detection = await det_repo.get_by_frigate_event(clean_event_id)
            if detection is None:
                return None
            snapshot_reading = await det_repo.get_snapshot_reading(clean_event_id)
            snapshot_candidates = await det_repo.list_snapshot_candidates(clean_event_id)
            video_top_frames = await det_repo.list_video_top_frames(clean_event_id)
            favorite_archive = await det_repo.get_favorite_archive(clean_event_id)
            audio_repo = AudioHistoryRepository(db)
            mapping_value = (settings.frigate.camera_audio_mapping or {}).get(detection.camera_name)
            try:
                audio_nearby, audio_suppressed = await audio_repo.get_audio_context(
                    target_time=detection.detection_time,
                    window_seconds=max(5, int(settings.frigate.audio_correlation_window_seconds or 300)),
                    mapping_value=mapping_value,
                    limit=10,
                )
            except Exception:
                audio_nearby, audio_suppressed = [], 0
            recorded_rows, trace_truncated = await CaptureDiagnosticsRepository(db).list_steps("bird", clean_event_id)

        # Local-only media checks (zero upstream network calls).
        has_cached_snapshot = bool(media_cache.has_snapshot(clean_event_id))
        has_cached_clip = bool(media_cache.has_clip(clean_event_id))
        has_recording_clip = bool(media_cache.has_recording_clip(clean_event_id))
        snapshot_metadata: dict[str, Any] | None = None
        try:
            meta_result = media_cache.get_snapshot_metadata(clean_event_id)
            raw_meta = await meta_result if inspect.isawaitable(meta_result) else meta_result
            if isinstance(raw_meta, dict):
                snapshot_metadata = raw_meta
        except Exception:
            snapshot_metadata = None
        try:
            has_archive_snapshot = bool(await archive_service.snapshot_path(clean_event_id))
            has_archive_video = bool(await archive_service.video_path(clean_event_id))
        except Exception:
            has_archive_snapshot = False
            has_archive_video = False

        has_snapshot = has_cached_snapshot or has_archive_snapshot
        has_clip = has_cached_clip or has_recording_clip or has_archive_video

        secrets = _safe_secrets()
        recorded_steps = [_sanitize_step_model(row, secrets) for row in recorded_rows]
        reconstructed_steps = [
            _sanitize_step_model(step.model_dump(mode="json"), secrets)
            for step in _build_bird_reconstructed_steps(
                detection,
                snapshot_reading=snapshot_reading,
                snapshot_candidates=snapshot_candidates,
                video_top_frames=video_top_frames,
                audio_nearby=audio_nearby,
                audio_suppressed=audio_suppressed,
                has_snapshot=has_snapshot,
                has_clip=has_clip,
                has_recording_clip=has_recording_clip,
                snapshot_metadata=snapshot_metadata,
                favorite_archive=favorite_archive,
            )
        ]
        trace_source, steps = merge_diagnostic_steps(recorded_steps, reconstructed_steps)

        input_evidence = (
            detection.classification_input.model_dump(mode="json")
            if detection.classification_input is not None
            else None
        )
        source_kind = (
            (input_evidence or {}).get("source")
            or (snapshot_metadata or {}).get("source")
            or ("manual" if clean_event_id.startswith("manual_") else "frigate")
        )
        decision_reason = (
            "video_result_blocked"
            if detection.video_result_blocked
            else (detection.video_classification_error or detection.reading_agreement)
        )
        summary = CaptureDiagnosticSummary(
            camera=sanitize_diagnostic_text(detection.camera_name, secrets=secrets, max_length=128),
            observed_at=format_utc_z(detection.detection_time),
            outcome=_bird_outcome(detection),
            display_name=detection.display_name,
            scientific_name=detection.scientific_name,
            score=detection.score,
            model_id=detection.video_classification_model_id or detection.classification_model_id,
            provider=detection.video_classification_provider,
            source_kind=str(source_kind) if source_kind else None,
            has_snapshot=has_snapshot,
            has_clip=has_clip,
            decision_reason=(
                sanitize_diagnostic_text(str(decision_reason), secrets=secrets, max_length=256)
                if decision_reason
                else None
            ),
        )

        evidence = sanitize_diagnostic_payload(
            {
                "detection": {
                    "id": detection.id,
                    "frigate_event": detection.frigate_event,
                    "camera_name": detection.camera_name,
                    "detection_time": format_utc_z(detection.detection_time),
                    "display_name": detection.display_name,
                    "category_name": detection.category_name,
                    "scientific_name": detection.scientific_name,
                    "common_name": detection.common_name,
                    "taxa_id": detection.taxa_id,
                    "species_id": detection.species_id,
                    "score": detection.score,
                    "manual_tagged": bool(detection.manual_tagged),
                    "is_hidden": bool(detection.is_hidden),
                    "is_favorite": bool(detection.is_favorite),
                    "reading_agreement": detection.reading_agreement,
                    "notified_at": format_utc_z(detection.notified_at) if detection.notified_at else None,
                },
                "frigate": {
                    "frigate_score": detection.frigate_score,
                    "sub_label": detection.sub_label,
                    "frigate_status": detection.frigate_status,
                    "frigate_missing_since": (
                        format_utc_z(detection.frigate_missing_since) if detection.frigate_missing_since else None
                    ),
                    "frigate_last_checked_at": (
                        format_utc_z(detection.frigate_last_checked_at) if detection.frigate_last_checked_at else None
                    ),
                    "frigate_last_error": detection.frigate_last_error,
                },
                "classification": {
                    "model_id": detection.classification_model_id,
                    "model_artifact_id": detection.model_artifact_id,
                    "model_output_index": detection.model_output_index,
                    "classification_input": input_evidence,
                    "initial_reading": (
                        {
                            "label": snapshot_reading.label,
                            "score": snapshot_reading.score,
                            "model_artifact_id": snapshot_reading.model_artifact_id,
                            "model_output_index": snapshot_reading.model_output_index,
                            "label_source": snapshot_reading.label_source,
                        }
                        if snapshot_reading is not None
                        else None
                    ),
                    "video_result_blocked": bool(detection.video_result_blocked),
                },
                "video": {
                    "status": detection.video_classification_status,
                    "label": detection.video_classification_label,
                    "score": detection.video_classification_score,
                    "provider": detection.video_classification_provider,
                    "backend": detection.video_classification_backend,
                    "model_id": detection.video_classification_model_id,
                    "input_source": detection.video_classification_input_source,
                    "timestamp": (
                        format_utc_z(detection.video_classification_timestamp)
                        if detection.video_classification_timestamp
                        else None
                    ),
                    "error": detection.video_classification_error,
                    "diagnostics": detection.video_classification_diagnostics,
                    "top_frames_count": len(video_top_frames),
                    "top_frames": video_top_frames[:10],
                },
                "audio": {
                    "audio_confirmed": bool(detection.audio_confirmed),
                    "audio_species": detection.audio_species,
                    "audio_score": detection.audio_score,
                    "nearby_matches": [
                        {
                            "species": item.get("species"),
                            "scientific_name": item.get("scientific_name"),
                            "confidence": item.get("confidence"),
                            "sensor_id": item.get("sensor_id"),
                            "offset_seconds": item.get("offset_seconds"),
                            "timestamp": item.get("timestamp"),
                        }
                        for item in audio_nearby[:10]
                    ],
                    "suppressed_count": audio_suppressed,
                },
                "media": {
                    "has_snapshot": has_snapshot,
                    "has_clip": has_clip,
                    "has_cached_snapshot": has_cached_snapshot,
                    "has_cached_clip": has_cached_clip,
                    "has_recording_clip": has_recording_clip,
                    "has_archive_snapshot": has_archive_snapshot,
                    "has_archive_video": has_archive_video,
                    "archive_state": detection.archive_state,
                    "favorite_archive": favorite_archive,
                    "snapshot_metadata": snapshot_metadata,
                    "snapshot_candidates_count": len(snapshot_candidates),
                    "snapshot_candidates": [
                        {
                            "candidate_id": c.get("candidate_id"),
                            "frame_index": c.get("frame_index"),
                            "frame_offset_seconds": c.get("frame_offset_seconds"),
                            "source_mode": c.get("source_mode"),
                            "clip_variant": c.get("clip_variant"),
                            "crop_box": c.get("crop_box"),
                            "crop_confidence": c.get("crop_confidence"),
                            "crop_strategy": c.get("crop_strategy"),
                            "classifier_label": c.get("classifier_label"),
                            "classifier_score": c.get("classifier_score"),
                            "ranking_score": c.get("ranking_score"),
                            "selected": c.get("selected"),
                            "snapshot_source": c.get("snapshot_source"),
                            "photo_hidden": c.get("photo_hidden"),
                        }
                        for c in snapshot_candidates[:12]
                    ],
                },
                "weather": {
                    "temperature": detection.temperature,
                    "condition": detection.weather_condition,
                    "cloud_cover": detection.weather_cloud_cover,
                    "wind_speed": detection.weather_wind_speed,
                    "wind_direction": detection.weather_wind_direction,
                    "precipitation": detection.weather_precipitation,
                    "rain": detection.weather_rain,
                    "snowfall": detection.weather_snowfall,
                    "illuminance_lux": detection.illuminance_lux,
                },
                "ai_analysis": {
                    "available": bool(detection.ai_analysis),
                    "timestamp": (
                        format_utc_z(detection.ai_analysis_timestamp) if detection.ai_analysis_timestamp else None
                    ),
                },
            },
            secrets=secrets,
            max_depth=10,
            max_nodes=4096,
            max_items=128,
        )

        return CaptureDiagnosticLogResponse(
            schema_version=CAPTURE_DIAGNOSTIC_LOG_SCHEMA_VERSION,
            generated_at=format_utc_z(datetime.now(timezone.utc)),
            app_version=_app_version(),
            capture_kind="bird",
            capture_id=clean_event_id,
            trace_source=trace_source,
            trace_truncated=trace_truncated,
            summary=summary,
            steps=steps,
            evidence=evidence if isinstance(evidence, dict) else {},
        )

    async def get_garden_diagnostics(self, capture_id: str) -> CaptureDiagnosticLogResponse | None:
        """Assemble the full sanitized diagnostic log for a Garden capture, or None if missing/blocked."""
        clean_capture_id = str(capture_id or "").strip()
        if not clean_capture_id:
            return None

        async with get_db() as db:
            garden_repo = GardenRepository(db)
            capture = await garden_repo.get(clean_capture_id)
            if capture is None:
                return None
            kept_media = await garden_repo.kept_media_record(clean_capture_id)
            recorded_rows, trace_truncated = await CaptureDiagnosticsRepository(db).list_steps(
                "garden", clean_capture_id
            )

        secrets = _safe_secrets()
        recorded_steps = [_sanitize_step_model(row, secrets) for row in recorded_rows]

        box_xywh = (
            (capture.automatic_check.box_xywh if capture.automatic_check else None)
            or (capture.crop.box_xywh if capture.crop else None)
            or (capture.identification.box_xywh if capture.identification else None)
            or (capture.motion_source.box_xywh if capture.motion_source else None)
        )
        frame_size = (
            (capture.crop.frame_size if capture.crop else None)
            or (capture.identification.frame_size if capture.identification else None)
            or _extract_recorded_frame_size(recorded_steps)
        )
        effective_long_edge_px = _compute_effective_crop_long_edge_px(box_xywh, frame_size)

        reconstructed_steps = [
            _sanitize_step_model(step.model_dump(mode="json"), secrets)
            for step in _build_garden_reconstructed_steps(
                capture,
                kept_media=kept_media,
                effective_long_edge_px=effective_long_edge_px,
                frame_size=frame_size,
            )
        ]
        trace_source, steps = merge_diagnostic_steps(recorded_steps, reconstructed_steps)

        active_ident = (
            capture.identification
            if capture.identification is not None and capture.identification.review != "dismissed"
            else None
        )
        display_name = (
            (capture.owner_identification.name if capture.owner_identification else None)
            or (active_ident.name if active_ident else None)
            or (capture.domestic_route.source_label if capture.domestic_route else None)
            or capture.label
        )
        scientific_name = (capture.owner_identification.scientific_name if capture.owner_identification else None) or (
            capture.domestic_route.source_scientific_name if capture.domestic_route else None
        )
        score = (
            (active_ident.score if active_ident and active_ident.score is not None else None) if active_ident else None
        )
        if score is None and capture.automatic_check and capture.automatic_check.naming_score is not None:
            score = capture.automatic_check.naming_score
        if score is None and capture.motion_source:
            score = capture.motion_source.detector_score
        if score is None and capture.domestic_route:
            score = capture.domestic_route.source_score

        model_id = (
            (
                capture.automatic_check.execution.model_id
                if capture.automatic_check and capture.automatic_check.execution
                else None
            )
            or (
                f"garden-speciesnet-{capture.automatic_check.variant}"
                if capture.automatic_check and capture.automatic_check.variant
                else None
            )
            or (f"garden-speciesnet-{capture.identification.variant}" if capture.identification else None)
            or (capture.domestic_route.source_model if capture.domestic_route else None)
        )
        provider = (
            capture.automatic_check.execution.provider
            if capture.automatic_check and capture.automatic_check.execution
            else None
        ) or (capture.identification.provider if capture.identification else None)
        source_kind = (
            "motion"
            if capture.motion_source is not None
            else ("domestic_route" if capture.domestic_route is not None else "frigate")
        )
        decision_reason = (
            capture.automatic_check.decision_reason
            if capture.automatic_check is not None and capture.automatic_check.decision_reason
            else (capture.identification.reason if capture.identification is not None else None)
        )
        has_clip = bool(capture.clip_kept or (kept_media is not None and kept_media.clip_state == "kept"))

        summary = CaptureDiagnosticSummary(
            camera=sanitize_diagnostic_text(capture.camera, secrets=secrets, max_length=128),
            observed_at=format_utc_z(capture.observed_at),
            outcome=capture.status,
            display_name=display_name,
            scientific_name=scientific_name,
            score=score,
            model_id=model_id,
            provider=provider,
            source_kind=source_kind,
            has_snapshot=bool(capture.has_snapshot),
            has_clip=has_clip,
            decision_reason=decision_reason,
        )

        auto_check_dict = (
            {
                **capture.automatic_check.model_dump(mode="json"),
                "effective_crop_long_edge_px": effective_long_edge_px,
                "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
            }
            if capture.automatic_check is not None
            else None
        )
        ident_dict = (
            {
                **capture.identification.model_dump(mode="json"),
                "effective_crop_long_edge_px": _compute_effective_crop_long_edge_px(
                    capture.identification.box_xywh, capture.identification.frame_size
                ),
                "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
            }
            if capture.identification is not None
            else None
        )
        crop_dict = (
            {
                **capture.crop.model_dump(mode="json"),
                "effective_crop_long_edge_px": _compute_effective_crop_long_edge_px(
                    capture.crop.box_xywh, capture.crop.frame_size
                ),
                "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
            }
            if capture.crop is not None
            else None
        )
        kept_media_dict = (
            {
                "photo_state": kept_media.photo_state,
                "photo_source": kept_media.photo_source,
                "photo_sha256": kept_media.photo_sha256,
                "photo_bytes": kept_media.photo_bytes,
                "clip_state": kept_media.clip_state,
                "clip_sha256": kept_media.clip_sha256,
                "clip_bytes": kept_media.clip_bytes,
                "source_start": kept_media.source_start,
                "source_end": kept_media.source_end,
                "retry_after": kept_media.retry_after,
            }
            if kept_media is not None
            else None
        )

        evidence = sanitize_diagnostic_payload(
            {
                "capture": {
                    "id": capture.id,
                    "frigate_event": capture.frigate_event,
                    "camera": capture.camera,
                    "label": capture.label,
                    "observed_at": format_utc_z(capture.observed_at),
                    "status": capture.status,
                    "has_snapshot": bool(capture.has_snapshot),
                    "reviewed_at": format_utc_z(capture.reviewed_at) if capture.reviewed_at else None,
                    "automation_overridden": bool(capture.automation_overridden),
                    "kept_photo_sha256": capture.kept_photo_sha256,
                    "clip_kept": bool(capture.clip_kept),
                },
                "motion_source": (
                    capture.motion_source.model_dump(mode="json") if capture.motion_source is not None else None
                ),
                "automatic_check": auto_check_dict,
                "identification": ident_dict,
                "owner_identification": (
                    capture.owner_identification.model_dump(mode="json")
                    if capture.owner_identification is not None
                    else None
                ),
                "domestic_route": (
                    capture.domestic_route.model_dump(mode="json") if capture.domestic_route is not None else None
                ),
                "crop": crop_dict,
                "kept_media": kept_media_dict,
                "crop_detail_floor": {
                    "effective_crop_long_edge_px": effective_long_edge_px,
                    "auto_naming_min_long_edge_px": AUTO_NAMING_MIN_LONG_EDGE,
                    "frame_size": list(frame_size) if frame_size else None,
                    "box_xywh": list(box_xywh) if box_xywh else None,
                },
            },
            secrets=secrets,
            max_depth=10,
            max_nodes=4096,
            max_items=128,
        )

        return CaptureDiagnosticLogResponse(
            schema_version=CAPTURE_DIAGNOSTIC_LOG_SCHEMA_VERSION,
            generated_at=format_utc_z(datetime.now(timezone.utc)),
            app_version=_app_version(),
            capture_kind="garden",
            capture_id=clean_capture_id,
            trace_source=trace_source,
            trace_truncated=trace_truncated,
            summary=summary,
            steps=steps,
            evidence=evidence if isinstance(evidence, dict) else {},
        )


capture_diagnostics_service = CaptureDiagnosticsService()
