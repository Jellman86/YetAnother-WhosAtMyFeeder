"""The owner's view of background work across every detection pipeline.

Shared by `GET /api/jobs` and the live status snapshot, so both count the same work.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from app.models.jobs import JobLaneSnapshot, JobSnapshotItem, JobsSnapshotResponse, JobVisibility
from app.services.auto_video_classifier_service import auto_video_classifier
from app.services.archive_service import archive_service
from app.services.full_visit_clip_service import full_visit_clip_service
from app.services.high_quality_snapshot_service import high_quality_snapshot_service
from app.utils.diagnostic_redaction import configured_secrets, redact_connection_error

__all__ = ["JobSnapshotItem", "JobsSnapshotResponse", "build_jobs_snapshot", "build_lanes"]

# The browser keys a backfill it watches over the stream as `backfill:<kind>:<uuid>` with the
# job kinds the rest of the UI knows. The snapshot has to say the same name, or the same backfill
# is two jobs: counted twice in the top bar while it runs, and remembered afterwards under a bare
# "Weather" with the word "completed" for a message.
_BACKFILL_JOB_KINDS = {"detections": "backfill", "weather": "weather_backfill"}


def _backfill_job_snapshots() -> list[dict[str, object]]:
    # Imported lazily to avoid binding the router module's mutable job store at
    # application import time.
    from app.routers.backfill import _JOB_STORE

    snapshots: list[dict[str, object]] = []
    for job in _JOB_STORE.values():
        status = str(job.status or "running").lower()
        if status not in {"running", "completed", "failed", "stale"}:
            status = "running"
        summary = str(job.message or "").strip()
        snapshots.append(
            {
                "id": f"backfill:{job.kind}:{job.id}",
                "event_id": None,
                "kind": _BACKFILL_JOB_KINDS.get(str(job.kind), str(job.kind)),
                "source": "owner",
                "status": status,
                # While it runs the phase is the phase; once it is over, what it did is the
                # useful line ("Updated 94 detection(s)"), not the status the tick already shows.
                "phase": "processing" if status == "running" else (summary or status),
                "current": max(0, int(job.processed or 0)),
                "total": max(0, int(job.total or 0)),
                "unit": "detections",
                "route": "/settings/data",
                "created_at": job.started_at,
                "updated_at": job.last_progress_at,
                "finished_at": job.finished_at,
                "error": job.message if status == "failed" else None,
                "visibility": "prominent",
            }
        )
    return snapshots


def build_lanes(items: list[JobSnapshotItem]) -> list[JobLaneSnapshot]:
    counts: dict[str, Counter[str]] = {}
    for item in items:
        counts.setdefault(item.kind, Counter())[item.status] += 1

    video_status = auto_video_classifier.get_status()
    hq_status = high_quality_snapshot_service.get_status()
    full_visit_status = full_visit_clip_service.get_status()
    capacities = {
        "auto_video": int(video_status.get("pending_capacity") or 0),
        "video_analysis": int(video_status.get("pending_capacity") or 0),
        "high_quality_snapshot": int(
            high_quality_snapshot_service.MAX_PENDING_QUEUE + high_quality_snapshot_service.MAX_DEFERRED_EVENTS
        ),
        "full_visit": int(full_visit_status.get("queue_capacity") or 0),
    }
    concurrency = {
        "auto_video": (
            int(video_status.get("max_concurrent_configured") or 1),
            int(video_status.get("max_concurrent_effective") or 0),
        ),
        "video_analysis": (
            int(video_status.get("max_concurrent_configured") or 1),
            int(video_status.get("max_concurrent_effective") or 0),
        ),
        "reclassify": (
            int(video_status.get("max_concurrent_configured") or 1),
            int(video_status.get("max_concurrent_effective") or 0),
        ),
        "high_quality_snapshot": (
            int(high_quality_snapshot_service.MAX_CONCURRENT_TASKS),
            int(high_quality_snapshot_service.MAX_CONCURRENT_TASKS),
        ),
        "full_visit": (
            int(full_visit_status.get("workers") or 0),
            int(full_visit_status.get("workers") or 0),
        ),
    }
    blockers = {
        "auto_video": "paused_after_failures" if video_status.get("circuit_open") else None,
        "video_analysis": (
            "paused_after_failures"
            if video_status.get("maintenance_circuit_open")
            else "waiting_for_live_detections"
            if video_status.get("throttled_for_live_pressure")
            else None
        ),
        "reclassify": "paused_after_failures" if video_status.get("manual_circuit_open") else None,
        "high_quality_snapshot": "waiting_for_capacity" if int(hq_status.get("deferred") or 0) > 0 else None,
        "full_visit": (
            "waiting_for_capacity"
            if int(full_visit_status.get("queued") or 0) >= int(full_visit_status.get("queue_capacity") or 1)
            else None
        ),
    }

    backlog_by_origin = video_status.get("durable_backlog_by_origin") or {}
    durable_backlog = {
        kind: int(backlog_by_origin.get(origin) or 0)
        for kind, origin in (("auto_video", "auto"), ("video_analysis", "batch"), ("reclassify", "manual"))
    }
    raw_counted_at = video_status.get("durable_backlog_counted_at")
    video_backlog_counted_at = raw_counted_at.strip() or None if isinstance(raw_counted_at, str) else None

    lanes: list[JobLaneSnapshot] = []
    for kind in sorted(set(counts) | {kind for kind, waiting in durable_backlog.items() if waiting}):
        kind_counts = counts.get(kind, Counter())
        queued = kind_counts["queued"] + kind_counts["retrying"]
        waiting_in_database = durable_backlog.get(kind, 0)
        running = kind_counts["running"] + kind_counts["stale"]
        if kind == "high_quality_snapshot":
            queued = max(queued, int(hq_status.get("durable_pending") or 0) - running)
        blocker = blockers.get(kind)
        configured, effective = concurrency.get(kind, (None, None))
        state = (
            "paused"
            if blocker == "paused_after_failures"
            else "running"
            if running
            else "queued"
            if queued or waiting_in_database
            else "idle"
        )
        lanes.append(
            JobLaneSnapshot(
                kind=kind,
                queued=queued,
                running=running,
                completed=kind_counts["completed"],
                failed=kind_counts["failed"],
                capacity=capacities.get(kind) or None,
                durable_backlog=waiting_in_database,
                durable_backlog_counted_at=video_backlog_counted_at if kind in durable_backlog else None,
                max_concurrent_configured=configured,
                max_concurrent_effective=effective,
                state=state,
                blocker=blocker,
            )
        )
    return lanes


def _job_sort_timestamp(item: JobSnapshotItem) -> float:
    """Return a stable UTC timestamp so limits keep the newest relevant work."""
    value = item.updated_at or item.finished_at or item.created_at
    if not value:
        return 0.0
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


# Fields a job fills from free text: a phase or an outcome sentence, and the error a failed job kept.
# A backfill or media failure quotes the exception, which can carry a request URL with credentials.
_FREE_TEXT_FIELDS = ("phase", "error")


def redact_job_text(job: dict[str, object], secrets: tuple[str, ...]) -> dict[str, object]:
    """A job with every free-text field made safe to show, export or push to a page."""
    cleaned = dict(job)
    for name in _FREE_TEXT_FIELDS:
        value = cleaned.get(name)
        if isinstance(value, str) and value:
            cleaned[name] = redact_connection_error(value, secrets)[:2048]
    return cleaned


def unique_by_id(jobs: list[dict[str, object]]) -> list[dict[str, object]]:
    """The first reading of each job id; later readings of the same job are dropped."""
    seen: set[str] = set()
    unique: list[dict[str, object]] = []
    for job in jobs:
        job_id = str(job.get("id") or "")
        if job_id and job_id in seen:
            continue
        seen.add(job_id)
        unique.append(job)
    return unique


async def build_jobs_snapshot(
    *,
    include_routine: bool = True,
    limit: int = 200,
    saved_high_quality_jobs: list[dict[str, object]] | None = None,
) -> JobsSnapshotResponse:
    """Every job the pipelines report, newest relevant first; lane totals count every item before the limit.

    The saved photograph jobs are a database read. A caller that refreshes often passes the rows it
    read recently instead of reading them again.
    """
    if saved_high_quality_jobs is None:
        saved_high_quality_jobs = await high_quality_snapshot_service.get_saved_jobs_snapshot()
    # The live in-memory reading of a job wins over its saved row, which may be half a minute old:
    # one job is never counted as both running and queued.
    raw_items = unique_by_id(
        [
            *auto_video_classifier.get_jobs_snapshot(),
            *high_quality_snapshot_service.get_jobs_snapshot(),
            *full_visit_clip_service.get_jobs_snapshot(),
            *archive_service.get_jobs_snapshot(),
            *_backfill_job_snapshots(),
            *saved_high_quality_jobs,
        ]
    )
    secrets = configured_secrets()
    items: list[JobSnapshotItem] = []
    for raw in map(lambda job: redact_job_text(job, secrets), raw_items):
        visibility: JobVisibility = (
            "routine"
            if str(raw.get("kind") or "") in {"auto_video", "high_quality_snapshot", "full_visit", "favorite_archive"}
            else "prominent"
        )
        item = JobSnapshotItem.model_validate({**raw, "visibility": visibility})
        if include_routine or item.visibility == "prominent":
            items.append(item)
    items.sort(
        key=lambda item: (
            0 if item.status in {"running", "stale"} else 1 if item.status in {"queued", "retrying"} else 2,
            -_job_sort_timestamp(item),
            item.id,
        )
    )
    lanes = build_lanes(items)
    items = items[:limit]
    return JobsSnapshotResponse(
        captured_at=datetime.now(timezone.utc).isoformat(),
        items=items,
        lanes=lanes,
    )
