import asyncio
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from pydantic import BaseModel, Field, JsonValue
from typing import List, Optional
from app.config import Settings as AppSettings, settings
from app.services.model_manager import (
    ModelDeletionError,
    is_retired_model,
    model_manager,
    registry_artifact_kind,
)
from app.services.model_activity import ActivityPhase, model_activity
from app.services.model_validation import activation_provider_recommendation, run_validation_probe
from app.services.settings_update import commit_settings_change
from app.models.ai_models import ModelMetadata, InstalledModel, DownloadProgress
from app.services.classifier_service import get_classifier
from app.auth import require_owner, AuthContext

router = APIRouter()


class ModelActionResponse(BaseModel):
    status: str
    message: str


class ModelDeleteResponse(BaseModel):
    status: str
    message: str
    bytes_freed: int


class ModelValidateDevice(BaseModel):
    device: str
    provider: str
    ok: bool
    latency_ms: Optional[float] = None
    backend: Optional[str] = None
    compiles: Optional[bool] = None
    finite: Optional[bool] = None
    baseline: bool = False
    images_evaluated: int = 0
    images_compared: int = 0
    matches_baseline: Optional[bool] = None
    error: Optional[str] = None


class ModelValidateResponse(BaseModel):
    model_id: str
    ok: bool
    provider: str
    reason: str
    latency_ms: Optional[float] = None
    devices: List[ModelValidateDevice] = Field(default_factory=list)
    providers: List[ModelValidateDevice] = Field(default_factory=list)
    image_flavor: Optional[str] = None
    # Fastest passing provider. It is applied only if subsequent activation succeeds,
    # so validating a candidate never mutates the currently live model session.
    best_provider: Optional[str] = None
    provider_set: bool = False


def _require_classifier_artifact(target: InstalledModel) -> None:
    metadata_kind = target.metadata.artifact_kind if target.metadata is not None else None
    artifact_kind = str(metadata_kind or registry_artifact_kind(target.id)).strip().lower()
    if artifact_kind != "classifier":
        raise HTTPException(
            status_code=409,
            detail=(
                "This artifact is a crop detector, not a classifier model. "
                "Crop detectors are managed by the automatic best-image policy."
            ),
        )


def _reject_retired_model(model_id: str) -> None:
    if is_retired_model(model_id):
        raise HTTPException(
            status_code=410,
            detail=(
                "This model has been retired from the current application. "
                "Its release assets remain available to older YA-WAMF versions until 3.0."
            ),
        )


@router.get("/models/available", response_model=List[ModelMetadata])
async def get_available_models(auth: AuthContext = Depends(require_owner)):
    """List all models available for download. Owner only."""
    return await model_manager.list_available_models()


@router.get("/models/installed", response_model=List[InstalledModel])
async def get_installed_models(auth: AuthContext = Depends(require_owner)):
    """List all currently installed models. Owner only."""
    return await model_manager.list_installed_models()


@router.get("/models/families/resolved", response_model=dict[str, dict[str, JsonValue]])
async def get_resolved_model_families(
    _auth: AuthContext = Depends(require_owner),
) -> dict[str, dict[str, JsonValue]]:
    """Resolve regional bird-model families from settings. Owner only."""
    return await model_manager.get_resolved_bird_model_families(
        country=settings.location.country,
        override=settings.classification.bird_model_region_override,
    )


@router.post("/models/{model_id}/download", response_model=ModelActionResponse)
async def download_model(model_id: str, background_tasks: BackgroundTasks, auth: AuthContext = Depends(require_owner)):
    """Download and install a specific model. Owner only."""
    _reject_retired_model(model_id)
    # Run in background
    background_tasks.add_task(model_manager.download_model, model_id)
    return {"status": "pending", "message": f"Download started for {model_id}"}


@router.get("/models/download-status/{model_id}", response_model=Optional[DownloadProgress])
async def get_download_status(model_id: str, auth: AuthContext = Depends(require_owner)):
    """Get the status of an ongoing model download. Owner only."""
    status = model_manager.get_download_status(model_id)
    if not status:
        return None
    return status


class ModelActivityResponse(BaseModel):
    """Models being downloaded or checked on this hardware right now, by model id."""

    activity: dict[str, ActivityPhase] = Field(
        description=(
            "Each model with work in progress and its phase: `downloading` or `validating`. A model that is "
            "absent has none. Garden's automatic check model is reported as `garden-speciesnet-4.0.3a`."
        )
    )


@router.get("/models/activity", response_model=ModelActivityResponse)
async def get_model_activity(auth: AuthContext = Depends(require_owner)) -> ModelActivityResponse:
    """Downloads and hardware checks in progress. Owner only.

    The server's account of work on models, whichever page or browser tab started it, so that
    Settings, the setup wizard, About and Garden records all state the same thing.
    """
    model_manager._cleanup_downloads()
    downloads = {model_id: progress.status for model_id, (progress, _at) in model_manager.active_downloads.items()}
    return ModelActivityResponse(activity=model_activity.phases(downloads))


@router.post("/models/{model_id}/validate", response_model=ModelValidateResponse)
async def validate_model(model_id: str, auth: AuthContext = Depends(require_owner)):
    """Validate an installed model and recommend its fastest passing provider.

    Sweeps every provider in the current image/host/model contract, records which
    passed, and returns the fastest verified provider. The recommendation is applied
    only if model activation subsequently succeeds, so validation cannot disturb the
    live model/provider pair. Clears the selection gate on success and restores the
    previously active model. Owner only.
    """
    _reject_retired_model(model_id)
    installed = await model_manager.list_installed_models()
    target = next((m for m in installed if m.id == model_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Model not installed")
    _require_classifier_artifact(target)
    if not target.ready:
        if target.reason == "catalogue_unavailable":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot validate {model_id}: species catalogue verification is unavailable or incomplete "
                    "for this model. Refresh or restore /data/species_catalog.db before validating."
                ),
            )
        raise HTTPException(
            status_code=409,
            detail=f"Model install is incomplete ({target.reason}); download it before validating.",
        )

    # The probe trial-activates the candidate and restores the previously active model
    # before returning, so no extra reconciliation is needed here. It is reported as work in
    # progress for as long as it runs, so every page and tab says the model is being checked.
    with model_activity.working(model_id, "validating"):
        result = await run_validation_probe(model_id)

    # Validation is a trial: keep the live model and its provider unchanged. The
    # recommended provider is applied atomically only after activation succeeds.
    result["provider_set"] = False
    return result


def _format_catalogue_activation_error(model_id: str, block: dict) -> str:
    verdict = str(block.get("verdict") or "unavailable")
    if verdict == "unavailable":
        return (
            f"Cannot activate {model_id}: the species catalogue database is unavailable. "
            "Check Health diagnostics or restore /data/species_catalog.db."
        )
    if verdict == "unregistered":
        return (
            f"Cannot activate {model_id}: this model checksum is not registered in the species catalogue. "
            "Refresh the species catalogue or update YA-WAMF."
        )
    if verdict == "incomplete_rows":
        return (
            f"Cannot activate {model_id}: the species catalogue output mapping for this model is incomplete. "
            "Refresh the species catalogue or restore /data/species_catalog.db from a backup before activating."
        )
    if verdict == "checksum_mismatch":
        if block.get("reason") == "installed_weights_checksum_mismatch":
            return (
                f"Cannot activate {model_id}: the installed model weights failed checksum verification. "
                "Re-download the model before activating."
            )
        return (
            f"Cannot activate {model_id}: the species catalogue output labels failed checksum verification. "
            "Refresh or restore the species catalogue."
        )
    if verdict == "width_mismatch":
        return f"Cannot activate {model_id}: the model output width does not match the species catalogue mapping."
    return f"Cannot activate {model_id}: species catalogue check failed ({verdict})."


@router.post("/models/{model_id}/activate", response_model=ModelActionResponse)
async def activate_model(model_id: str, background_tasks: BackgroundTasks, auth: AuthContext = Depends(require_owner)):
    """Set a specific model as the active classifier. Owner only.

    Post-install selection gate: a model this host has never validated cannot be
    activated through the API — the caller must run `/validate` first. This guards
    every path (Model Manager, the settings picker, a raw POST), not just the UI.
    """
    _reject_retired_model(model_id)
    installed = await model_manager.list_installed_models()
    target = next((m for m in installed if m.id == model_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Model not installed")
    _require_classifier_artifact(target)
    if not target.validated:
        raise HTTPException(
            status_code=409,
            detail="This model has not been validated on your hardware yet. Run validation before selecting it.",
        )

    success = await model_manager.activate_model(model_id)
    if not success:
        block = model_manager.consume_activation_block(model_id)
        if block is not None:
            raise HTTPException(status_code=409, detail=_format_catalogue_activation_error(model_id, block))
        raise HTTPException(status_code=404, detail="Model not installed")

    recommended_provider = activation_provider_recommendation(
        model_id,
        artifact_sha256=(target.metadata.sha256 if target.metadata else None),
    )

    from app.services.second_opinion_policy import models_are_same
    from app.services.second_opinion_service import second_opinion_service

    secondary_cleared = False

    def select_activated_model(candidate: AppSettings) -> None:
        nonlocal secondary_cleared
        # Keep classification.model in sync so config.json reflects the active model.
        candidate.classification.model = model_id
        # Provider evidence is model-specific. Never carry an explicit provider
        # selected for the previous model across activation when this model has no
        # current-image recommendation; ``auto`` will select from the new model's
        # globally safe or host-validated contract.
        candidate.classification.inference_provider = recommended_provider or "auto"
        # A model promoted to primary can no longer serve as the second-opinion model.
        if models_are_same(candidate.classification.secondary_model_id, model_id):
            candidate.classification.secondary_model_id = None
            secondary_cleared = True

    await commit_settings_change(select_activated_model)
    await second_opinion_service.invalidate()

    # Reload the classifier in the background to prevent blocking API timeouts
    # when loading heavy models across multiple worker processes.
    classifier = get_classifier()
    background_tasks.add_task(classifier.reload_bird_model)

    try:
        from app.services.broadcaster import broadcaster

        changed_fields = ["active_model_id", "inference_provider"]
        if secondary_cleared:
            changed_fields.append("secondary_model_id")
        await broadcaster.broadcast(
            {
                "type": "settings_updated",
                "data": {
                    "changed_fields": changed_fields,
                    "updated_by": auth.username,
                },
            }
        )
    except Exception:
        pass

    return {"status": "success", "message": f"Model {model_id} activated"}


@router.delete("/models/{model_id:path}", response_model=ModelDeleteResponse)
async def delete_model(model_id: str, auth: AuthContext = Depends(require_owner)):
    """Delete an installed model's files. Owner only.

    Irreversible: the model has to be downloaded again to come back. The active
    model and a model mid-download are both refused, so this cannot take the
    classifier out from under itself.

    The path converter is deliberate: region variants are addressed as
    `family/region`, so the id contains a slash.
    """
    try:
        freed = await asyncio.to_thread(model_manager.delete_installed_model, model_id)
    except ModelDeletionError as error:
        message = str(error)
        status_code = 404 if "not installed" in message else 409
        raise HTTPException(status_code=status_code, detail=message) from error
    from app.services.second_opinion_policy import models_are_same
    from app.services.second_opinion_service import second_opinion_service

    await second_opinion_service.invalidate(model_id)

    base_model_id = str(model_id).split("/", 1)[0]
    configured_secondary = settings.classification.secondary_model_id
    should_clear_secondary = models_are_same(configured_secondary, model_id)
    if not should_clear_secondary and models_are_same(configured_secondary, base_model_id):
        still_installed = await asyncio.to_thread(model_manager.is_classifier_installed, base_model_id)
        should_clear_secondary = not still_installed

    if should_clear_secondary:
        secondary_cleared = False

        def clear_deleted_secondary_model(candidate: AppSettings) -> None:
            nonlocal secondary_cleared
            if models_are_same(candidate.classification.secondary_model_id, model_id) or models_are_same(
                candidate.classification.secondary_model_id, base_model_id
            ):
                candidate.classification.secondary_model_id = None
                secondary_cleared = True

        await commit_settings_change(clear_deleted_secondary_model)

        if secondary_cleared:
            try:
                from app.services.broadcaster import broadcaster

                await broadcaster.broadcast(
                    {
                        "type": "settings_updated",
                        "data": {
                            "changed_fields": ["secondary_model_id"],
                            "updated_by": auth.username,
                        },
                    }
                )
            except Exception:
                pass

    return {
        "status": "deleted",
        "message": f"Deleted {model_id}. Download it again to restore it.",
        "bytes_freed": freed,
    }
