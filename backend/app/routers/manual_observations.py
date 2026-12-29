from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

from app.auth import AuthContext, require_owner
from app.repositories.manual_observation_repository import ManualObservationDraft
from app.services.manual_observation_service import manual_observation_service
from app.utils.api_datetime import serialize_api_datetime


router = APIRouter(prefix="/manual-observations", tags=["manual observations"])


class ManualObservationPrediction(BaseModel):
    label: str
    score: float
    model_id: str | None = None
    model_name: str | None = None
    inference_provider: str | None = None
    inference_backend: str | None = None
    input_source: str | None = None
    input_is_cropped: bool | None = None
    scientific_name: str | None = None
    common_name: str | None = None
    taxa_id: int | None = None
    photo_url: str | None = Field(
        default=None, description="This species' best frame in a video, cropped to the bird; null without one."
    )
    scene_url: str | None = Field(default=None, description="The whole frame photo_url was cropped from.")
    frame_offset_seconds: float | None = Field(default=None, description="Where in the video that frame is.")


class ManualObservationResponse(BaseModel):
    id: str
    status: Literal["queued", "analyzing", "ready", "failed", "saved"]
    media_type: Literal["image", "video"]
    original_filename: str
    content_type: str
    content_sha256: str
    size_bytes: int
    progress_current: int
    progress_total: int
    progress_percent: int
    progress_message: str | None = None
    predictions: list[ManualObservationPrediction] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    saved_event_id: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    location_source: Literal["image_metadata", "manual_pin"] | None = None
    captured_at: str | None = Field(
        default=None,
        description=(
            "When the file says it was taken, in UTC: EXIF DateTimeOriginal (then DateTime), or an MP4/MOV "
            "creation time. An EXIF time without an offset is read in the server's TZ. Null when absent or implausible."
        ),
    )
    captured_at_source: Literal["exif", "video_metadata", "none"] = Field(
        default="none", description="Where captured_at came from; none when the file holds no usable capture time."
    )
    preview_url: str
    media_url: str
    created_at: str | None = None
    updated_at: str | None = None


class ManualObservationConfirmRequest(BaseModel):
    label: str = Field(min_length=1, max_length=255)
    camera_name: str = Field(default="Manual upload", max_length=100)
    notes: str | None = Field(default=None, max_length=1000)
    observed_at: datetime | None = Field(
        default=None, description="When the sighting happened. Null uses the file's captured_at, then the save time."
    )
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    location_source: Literal["image_metadata", "manual_pin", "none"] | None = None

    @model_validator(mode="after")
    def validate_location(self) -> "ManualObservationConfirmRequest":
        has_latitude = self.latitude is not None
        has_longitude = self.longitude is not None
        if has_latitude != has_longitude:
            raise ValueError("Latitude and longitude must be supplied together.")
        if self.location_source == "none" and (has_latitude or has_longitude):
            raise ValueError("A removed location cannot include coordinates.")
        if self.location_source == "manual_pin" and not (has_latitude and has_longitude):
            raise ValueError("A manual pin requires latitude and longitude.")
        return self


class ManualObservationSavedResponse(BaseModel):
    status: Literal["saved"]
    event_id: str
    detection_url: str


class ManualObservationDeleteResponse(BaseModel):
    status: Literal["deleted"]
    id: str


def _response(draft: ManualObservationDraft) -> ManualObservationResponse:
    total = max(0, draft.progress_total)
    current = max(0, min(draft.progress_current, total)) if total else 0
    percent = round(current / total * 100) if total else (100 if draft.status in {"ready", "saved"} else 0)
    predictions = []
    for position, item in enumerate(draft.results or []):
        label = str(item.get("label") or "").strip()
        if label:
            photo = item.get("photo") if isinstance(item.get("photo"), dict) else None
            species_base = f"/api/manual-observations/{draft.id}/species/{position}"
            offset = (photo or {}).get("frame_offset_seconds")
            predictions.append(
                ManualObservationPrediction(
                    label=label,
                    score=float(item.get("score") or 0),
                    photo_url=f"{species_base}/photo" if photo else None,
                    scene_url=f"{species_base}/scene" if photo else None,
                    frame_offset_seconds=float(offset) if isinstance(offset, (int, float)) else None,
                    **{
                        key: item.get(key)
                        for key in (
                            "model_id",
                            "model_name",
                            "inference_provider",
                            "inference_backend",
                            "input_source",
                            "input_is_cropped",
                            "scientific_name",
                            "common_name",
                            "taxa_id",
                        )
                        if item.get(key) is not None
                    },
                )
            )
    return ManualObservationResponse(
        id=draft.id,
        status=draft.status,
        media_type=draft.media_type,
        original_filename=draft.original_filename,
        content_type=draft.content_type,
        content_sha256=draft.content_sha256,
        size_bytes=draft.size_bytes,
        progress_current=current,
        progress_total=total,
        progress_percent=percent,
        progress_message=draft.progress_message,
        predictions=predictions,
        error_code=draft.error_code,
        error_message=draft.error_message,
        saved_event_id=draft.saved_event_id,
        latitude=draft.latitude,
        longitude=draft.longitude,
        location_source=draft.location_source,
        captured_at=serialize_api_datetime(draft.captured_at) if draft.captured_at else None,
        captured_at_source=(
            draft.captured_at_source
            if draft.captured_at and draft.captured_at_source in {"exif", "video_metadata"}
            else "none"
        ),
        preview_url=f"/api/manual-observations/{draft.id}/preview",
        media_url=f"/api/manual-observations/{draft.id}/media",
        created_at=serialize_api_datetime(draft.created_at),
        updated_at=serialize_api_datetime(draft.updated_at),
    )


@router.post("", response_model=ManualObservationResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_manual_observation(
    media: UploadFile = File(...), _auth: AuthContext = Depends(require_owner)
) -> ManualObservationResponse:
    return _response(await manual_observation_service.create(media))


@router.get("/{draft_id}", response_model=ManualObservationResponse)
async def get_manual_observation(
    draft_id: str, _auth: AuthContext = Depends(require_owner)
) -> ManualObservationResponse:
    return _response(await manual_observation_service.get(draft_id))


@router.post("/{draft_id}/retry", response_model=ManualObservationResponse, status_code=status.HTTP_202_ACCEPTED)
async def retry_manual_observation(
    draft_id: str, _auth: AuthContext = Depends(require_owner)
) -> ManualObservationResponse:
    return _response(await manual_observation_service.retry(draft_id))


@router.post("/{draft_id}/confirm", response_model=ManualObservationSavedResponse)
async def confirm_manual_observation(
    draft_id: str, body: ManualObservationConfirmRequest, _auth: AuthContext = Depends(require_owner)
) -> ManualObservationSavedResponse:
    event_id = await manual_observation_service.confirm(
        draft_id,
        label=body.label,
        camera_name=body.camera_name,
        notes=body.notes,
        observed_at=body.observed_at,
        latitude=body.latitude,
        longitude=body.longitude,
        location_source=body.location_source,
    )
    from app.services.review_queue_cache import invalidate_review_queue_cache

    invalidate_review_queue_cache()
    return ManualObservationSavedResponse(status="saved", event_id=event_id, detection_url=f"/events?event={event_id}")


@router.delete("/{draft_id}", response_model=ManualObservationDeleteResponse)
async def delete_manual_observation(
    draft_id: str, _auth: AuthContext = Depends(require_owner)
) -> ManualObservationDeleteResponse:
    await manual_observation_service.delete(draft_id)
    return ManualObservationDeleteResponse(status="deleted", id=draft_id)


@router.get("/{draft_id}/preview", response_class=Response)
@router.head("/{draft_id}/preview", response_class=Response, include_in_schema=False)
async def preview_manual_observation(draft_id: str, _auth: AuthContext = Depends(require_owner)):
    draft = await manual_observation_service.get(draft_id)
    path = manual_observation_service.directory(draft.id) / "preview.jpg"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Preview unavailable.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@router.get("/{draft_id}/species/{position}/{view}", response_class=Response)
@router.head("/{draft_id}/species/{position}/{view}", response_class=Response, include_in_schema=False)
async def species_photo_manual_observation(
    draft_id: str,
    position: int,
    view: Literal["photo", "scene"],
    _auth: AuthContext = Depends(require_owner),
):
    path = await manual_observation_service.species_photo_path(draft_id, position, scene=view == "scene")
    if path is None:
        raise HTTPException(status_code=404, detail="No frame shows this species.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@router.get("/{draft_id}/media", response_class=Response)
@router.head("/{draft_id}/media", response_class=Response, include_in_schema=False)
async def media_manual_observation(draft_id: str, _auth: AuthContext = Depends(require_owner)):
    draft = await manual_observation_service.get(draft_id)
    path = manual_observation_service.directory(draft.id) / draft.source_filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Original media unavailable.")
    return FileResponse(
        path,
        media_type=draft.content_type,
        filename=draft.original_filename,
        headers={"Cache-Control": "private, no-store"},
    )
