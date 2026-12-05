"""Feeder refills: record one, list a window of them, delete one (#946). Owner only.

Refill times show when someone was in the garden, so guests never read them.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, Field

from app.auth import AuthContext, require_owner
from app.database import get_db
from app.models.feeder_refill import RefillSource, StoredRefill
from app.repositories.feeder_refill_repository import FeederRefillRepository
from app.services.feeder_refills import (
    NOTE_MAX_LENGTH,
    CameraListSource,
    SOURCE_EVENT_ID_MAX_LENGTH,
    RefillOutcome,
    RefillRefused,
    RefillRequest,
    record_refill,
)
from app.services.refill_cameras import read_refill_cameras, refill_cameras_for
from app.utils.api_datetime import ExactInstant, serialize_api_datetime, utc_naive_datetime, utc_naive_now

router = APIRouter(prefix="/refills", tags=["refills"])

DEFAULT_WINDOW = timedelta(days=30)
MAX_WINDOW = timedelta(days=400)
MAX_LIMIT = 500
MAX_OFFSET = 100_000


class FeederRefill(BaseModel):
    id: int
    refilled_at: str = Field(description="When the feeder was filled, in UTC")
    camera_name: str | None = Field(description="The camera watching that feeder; null when none was given")
    source: RefillSource = Field(description="manual: recorded in YA-WAMF; api: sent by an automation; mqtt: by MQTT")
    note: str | None = Field(description="Plain text, one line; show it as text, never as markup")
    source_event_id: str | None = Field(description="The automation's own id for the event, when it sent one")
    created_at: str = Field(description="When YA-WAMF stored the refill, in UTC")


class FeederRefillCreate(BaseModel):
    refilled_at: ExactInstant | None = Field(
        default=None,
        description="When the feeder was filled, with its offset. Null records it now. A time in the future is refused.",
    )
    camera_name: str | None = Field(
        default=None, max_length=100, description="A configured camera or null; a blank name also means no camera"
    )
    source: Literal["manual", "api"] = Field(
        default="api", description="manual when the owner recorded it in YA-WAMF; api for an automation"
    )
    note: str | None = Field(default=None, max_length=NOTE_MAX_LENGTH)
    source_event_id: str | None = Field(
        default=None,
        max_length=SOURCE_EVENT_ID_MAX_LENGTH,
        description="A printable automation event id; retrying it returns the same refill while that refill exists",
    )


class FeederRefillRecorded(BaseModel):
    outcome: RefillOutcome = Field(
        description=(
            "recorded: stored as a new refill; same_event: this automation event id was already stored; "
            "within_cooldown: a refill of the same camera was already stored within 15 minutes"
        )
    )
    refill: FeederRefill = Field(description="The refill stored now, or the one already stored that this repeats")


class FeederRefillPage(BaseModel):
    items: list[FeederRefill]
    total: int = Field(description="Refills in the window")
    limit: int
    offset: int
    start: str
    end: str
    latest: FeederRefill | None = Field(
        default=None,
        description="The newest refill at or before end, inside the window or not; null when there is none",
    )


class RefillCameraList(BaseModel):
    cameras: list[str] = Field(description="The cameras a refill may name, in the order Settings or Frigate lists them")
    source: CameraListSource = Field(
        description=(
            "chosen: the cameras chosen under Cameras to watch; frigate: none are chosen, so every Frigate camera "
            "is watched and this is Frigate's list; frigate_unreadable: none are chosen and Frigate's list could "
            "not be read, so a refill can be recorded only without a camera"
        )
    )


class FeederRefillDeleted(BaseModel):
    id: int
    deleted: bool = Field(description="Always true; the refill is gone and cannot be restored")


def _refill(stored: StoredRefill) -> FeederRefill:
    return FeederRefill(
        id=stored.id,
        refilled_at=serialize_api_datetime(stored.refilled_at) or "",
        camera_name=stored.camera_name,
        source=stored.source,
        note=stored.note,
        source_event_id=stored.source_event_id,
        created_at=serialize_api_datetime(stored.created_at) or "",
    )


@router.get("", response_model=FeederRefillPage)
async def list_refills(
    response: Response,
    start: ExactInstant | None = Query(None, description="Earliest refill time, with its offset; 30 days before end"),
    end: ExactInstant | None = Query(None, description="Latest refill time, with its offset; now when left out"),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    auth: AuthContext = Depends(require_owner),
) -> FeederRefillPage:
    """Refills in a window of at most 400 days, newest first."""
    window_end = utc_naive_datetime(end) if end is not None else utc_naive_now()
    if start is None:
        window_start = max(window_end, datetime.min + DEFAULT_WINDOW) - DEFAULT_WINDOW
    else:
        window_start = utc_naive_datetime(start)
    if window_start > window_end:
        raise HTTPException(status_code=422, detail="The window's start must not be after its end.")
    if window_end - window_start > MAX_WINDOW:
        raise HTTPException(status_code=422, detail="Ask for at most 400 days of refills at a time.")
    response.headers["Cache-Control"] = "no-store"
    async with get_db() as db:
        repository = FeederRefillRepository(db)
        items, total = await repository.in_window(window_start, window_end, limit=limit, offset=offset)
        latest = await repository.latest(window_end)
    return FeederRefillPage(
        items=[_refill(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
        start=serialize_api_datetime(window_start) or "",
        end=serialize_api_datetime(window_end) or "",
        latest=_refill(latest) if latest else None,
    )


@router.get("/cameras", response_model=RefillCameraList)
async def list_refill_cameras(response: Response, auth: AuthContext = Depends(require_owner)) -> RefillCameraList:
    """The cameras a refill may name, as the record dialog offers them."""
    cameras = await read_refill_cameras()
    response.headers["Cache-Control"] = "no-store"
    return RefillCameraList(cameras=list(cameras.names), source=cameras.source)


@router.post(
    "",
    response_model=FeederRefillRecorded,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": FeederRefillRecorded, "description": "Already stored; nothing new was recorded"}},
)
async def create_refill(
    body: FeederRefillCreate, response: Response, auth: AuthContext = Depends(require_owner)
) -> FeederRefillRecorded:
    """Record a refill. A repeat of one already stored records nothing new and returns that one with 200."""
    request = RefillRequest(
        source=body.source,
        refilled_at=body.refilled_at,
        camera_name=body.camera_name,
        note=body.note,
        source_event_id=body.source_event_id,
    )
    cameras = await refill_cameras_for(body.camera_name)
    try:
        async with get_db() as db:
            decision = await record_refill(FeederRefillRepository(db), request, now=utc_naive_now(), cameras=cameras)
    except RefillRefused as refused:
        raise HTTPException(status_code=422, detail=str(refused)) from refused
    if decision.refill is None:
        raise HTTPException(status_code=500, detail="The refill could not be stored. Try again.")
    if decision.outcome != "recorded":
        response.status_code = status.HTTP_200_OK
    return FeederRefillRecorded(outcome=decision.outcome, refill=_refill(decision.refill))


@router.delete("/{refill_id}", response_model=FeederRefillDeleted)
async def delete_refill(
    refill_id: int = Path(ge=1, le=2**63 - 1), auth: AuthContext = Depends(require_owner)
) -> FeederRefillDeleted:
    """Delete a refill permanently. It cannot be restored; record it again if it was deleted by mistake."""
    async with get_db() as db:
        deleted = await FeederRefillRepository(db).delete(refill_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="No refill has that id. It may already have been deleted.")
    return FeederRefillDeleted(id=refill_id, deleted=True)
