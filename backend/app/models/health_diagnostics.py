"""Pure Pydantic contracts for live measured health problems."""

from typing import Literal

from pydantic import BaseModel

SUPPORT_SNAPSHOT_SCHEMA_VERSION = "2026-12-20.system-support-snapshot.v1"

MeasuredHealthProblemSeverity = Literal["warning", "error"]


class MeasuredHealthProblem(BaseModel):
    """One genuine live health problem derived strictly from current measured state."""

    id: str
    component: str
    severity: MeasuredHealthProblemSeverity
    title: str
    summary: str
    action_hint: str | None = None
