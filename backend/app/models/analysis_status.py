"""The video analysis queue's reported state."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class AnalysisStatusResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Optional[str] = None
    pending: int
    active: int
    circuit_open: bool
    open_until: Optional[str] = None
    failure_count: Optional[int] = None
    media_misses_common: Optional[bool] = Field(
        None,
        description=(
            "Whether Frigate had no event or clip in enough recent automatic video runs to need the owner: "
            "at least 5 of the last 15 to 50, and a quarter or more of them."
        ),
    )
    media_miss_count: Optional[int] = Field(
        None, description="Recent automatic video runs, of `media_attempts`, for which Frigate had no event or clip."
    )
    media_attempts: Optional[int] = Field(
        None, description="Automatic video runs measured, the most recent 50 at most."
    )
    pending_capacity: Optional[int] = None
    pending_available: Optional[int] = None
    # `pending` counts the memory queue. These count the jobs waiting in the database behind it
    # (#1213), as the backlog watchdog last counted them, by who started them: auto, manual, batch.
    durable_backlog: Optional[int] = None
    durable_backlog_by_origin: Optional[dict[str, int]] = None
    durable_backlog_counted_at: Optional[str] = None
    restore_page_size: Optional[int] = None
    automatic_backlog_max_age_hours: Optional[float] = None
    # Jobs settled without running since the service started, by the error code kept on the capture.
    settled_jobs_by_reason: Optional[dict[str, int]] = None
    max_concurrent_configured: Optional[int] = None
    max_concurrent_effective: Optional[int] = None
    mqtt_pressure_level: Optional[str] = None
    throttled_for_mqtt_pressure: Optional[bool] = None
    throttled_for_live_pressure: Optional[bool] = None
    maintenance_starvation_relief_active: Optional[bool] = None
    live_pressure_active: Optional[bool] = None
    live_in_flight: Optional[int] = None
    live_queued: Optional[int] = None
    mqtt_in_flight: Optional[int] = None
    mqtt_in_flight_capacity: Optional[int] = None
    oldest_maintenance_pending_age_seconds: Optional[float] = None
    pending_maintenance: Optional[int] = None
    active_maintenance: Optional[int] = None
    queue_limit: Optional[int] = None
    scan_limit: Optional[int] = None
    scan_truncated: Optional[bool] = None
    remaining_candidates: Optional[int] = None
    maintenance_state: Optional[str] = None
    maintenance_status_message: Optional[str] = None
    maintenance_seconds_since_progress: Optional[float] = None
