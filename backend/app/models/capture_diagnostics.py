"""Response contracts for owner-only per-capture diagnostic logs."""

from typing import Any, Literal

from pydantic import BaseModel, Field

CAPTURE_DIAGNOSTIC_LOG_SCHEMA_VERSION = "2026-12-20.capture-diagnostic-log.v1"

CaptureDiagnosticKind = Literal["bird", "garden"]
CaptureDiagnosticStepStatus = Literal["ok", "info", "skipped", "fallback", "veto", "error"]
CaptureDiagnosticStage = Literal[
    "trigger",
    "frigate",
    "media",
    "crop",
    "classification",
    "audio",
    "video",
    "policy",
    "storage",
    "notification",
    "owner_action",
    "second_opinion",
]


class CaptureDiagnosticStep(BaseModel):
    """One chronological pipeline step in a capture's diagnostic log."""

    id: str
    timestamp: str
    stage: CaptureDiagnosticStage
    title: str
    status: CaptureDiagnosticStepStatus
    summary: str | None = None
    duration_ms: float | None = Field(None, ge=0)
    data: dict[str, Any] = Field(default_factory=dict)


class CaptureDiagnosticSummary(BaseModel):
    """Headline outcome and provenance for a bird or Garden capture."""

    camera: str
    observed_at: str
    outcome: str
    display_name: str | None = None
    scientific_name: str | None = None
    score: float | None = None
    model_id: str | None = None
    provider: str | None = None
    source_kind: str | None = None
    has_snapshot: bool
    has_clip: bool
    decision_reason: str | None = None


class CaptureDiagnosticLogResponse(BaseModel):
    """Full sanitized diagnostic timeline and subsystem evidence for one capture."""

    schema_version: str = CAPTURE_DIAGNOSTIC_LOG_SCHEMA_VERSION
    generated_at: str
    app_version: str
    capture_kind: CaptureDiagnosticKind
    capture_id: str
    trace_source: Literal["recorded", "reconstructed", "hybrid"]
    trace_truncated: bool = False
    summary: CaptureDiagnosticSummary
    steps: list[CaptureDiagnosticStep]
    evidence: dict[str, Any]


class RecentCaptureDiagnosticItem(BaseModel):
    """Bounded recent capture summary for owner-only Health capture log browsing.

    Uses the same ``outcome`` vocabulary as per-capture logs, including
    ``"hidden"`` for soft-hidden bird detections because this contract is
    strictly owner-only diagnostics.
    """

    capture_kind: CaptureDiagnosticKind
    capture_id: str
    observed_at: str
    camera: str
    display_name: str | None = None
    scientific_name: str | None = None
    outcome: str
    score: float | None = None
    decision_reason: str | None = None
    has_recorded_steps: bool
    recorded_steps_count: int = Field(0, ge=0)
    has_issues: bool = False
    last_recorded_at: str | None = None


class RecentCaptureDiagnosticsResponse(BaseModel):
    """Bounded recent bird and Garden captures enriched with trace summary metadata."""

    generated_at: str
    items: list[RecentCaptureDiagnosticItem]
