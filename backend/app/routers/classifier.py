"""Classifier endpoints for model status, debugging, and downloads."""

import asyncio
import io
import os
import tarfile
import tempfile
from fastapi import APIRouter, UploadFile, File, Depends, Request, HTTPException, Query
from pydantic import BaseModel, Field, JsonValue
import structlog
from pathlib import Path

from app.utils.diagnostic_redaction import safe_error_message
from app.models.classifier_status import ClassifierStatusResponse, visitor_classifier_status
from app.services.classifier_service import get_classifier
from app.services.provider_revalidation import ProviderValidationStatus, provider_revalidation
from app.services.personalization_service import personalization_service
from app.config import settings
from app.auth import require_owner, AuthContext
from app.auth import get_auth_context_with_legacy
from app.ratelimit import guest_rate_limit
from app.utils.image_io import MAX_IMAGE_BYTES, decode_image_bytes

router = APIRouter(prefix="/classifier", tags=["classifier"])


async def _decode_upload(image: UploadFile, *, convert_rgb: bool = False):
    """Read one uploaded image within the shared byte and pixel bounds.

    Oversized uploads are refused with 413 before any classification work;
    other decode failures propagate to the caller's existing error handling.
    """
    contents = await image.read(MAX_IMAGE_BYTES + 1)
    if len(contents) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Image exceeds the {MAX_IMAGE_BYTES // 1024 // 1024} MB limit.",
        )
    try:
        return await asyncio.to_thread(decode_image_bytes, contents, convert_rgb=convert_rgb)
    except ValueError as exc:
        if "pixel limit" in str(exc):
            raise HTTPException(status_code=413, detail=safe_error_message(exc)) from exc
        raise


def _prepare_download_paths(models_dir: Path, *paths: Path, replace: bool = False) -> bool:
    """Create the model directory and optionally remove existing download targets."""
    models_dir.mkdir(parents=True, exist_ok=True)
    already_present = all(path.exists() for path in paths)
    if replace:
        for path in paths:
            path.unlink(missing_ok=True)
    return already_present


def _extract_tflite(archive: bytes) -> bytes | None:
    """Extract the preferred TFLite payload from a downloaded tar archive."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        members = [member for member in tar.getmembers() if member.name.endswith(".tflite")]
        preferred = next((member for member in members if "int8" not in member.name.lower()), None)
        selected = preferred or next(iter(members), None)
        if selected is None:
            return None
        extracted = tar.extractfile(selected)
        return extracted.read() if extracted else None


def _write_download(path: Path, content: bytes | str) -> None:
    """Atomically write a downloaded model asset outside the async event loop."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    encoding = None if isinstance(content, bytes) else "utf-8"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode=mode,
            encoding=encoding,
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


log = structlog.get_logger()


class ClassifierLabelsResponse(BaseModel):
    labels: list[str]


class ClassifierDownloadResponse(BaseModel):
    status: str
    message: str
    labels_count: int | None = None
    path: str | None = None
    model: str | None = None
    input_size: str | None = None


class ClassifierPredictionResponse(BaseModel):
    rank: int
    label: str
    score: float


class ImageClassificationResponse(BaseModel):
    status: str
    model_id: str | None = None
    inference_backend: str | None = None
    active_provider: str | None = None
    inference_ms: float | None = None
    image_size: list[int] | None = None
    predictions: list[ClassifierPredictionResponse] = Field(default_factory=list)
    error: str | None = None
    traceback: str | None = None


class ClassifierTestResponse(BaseModel):
    status: str | None = None
    image_size: tuple[int, int] | None = None
    image_mode: str | None = None
    results: list[dict[str, JsonValue]] = Field(default_factory=list)
    error: str | None = None
    traceback: str | None = None


class _LiveClassifierProxy:
    """Compatibility proxy that always delegates to the current singleton."""

    def __getattr__(self, name: str):
        return getattr(get_classifier(), name)

    def __setattr__(self, name: str, value) -> None:
        setattr(get_classifier(), name, value)

    def __delattr__(self, name: str) -> None:
        # Reads and writes reach the live classifier, so removals must too: a test patch
        # undone by deletion would otherwise outlive its test on the shared classifier.
        delattr(get_classifier(), name)


# Keep the old module attribute for diagnostics/tests that import it, but make
# it a live proxy rather than a captured singleton. After a settings-driven
# reload that calls shutdown_classifier(), any real cached ClassifierService
# reference would point at a closed coordinator (issue #50).
classifier_service = _LiveClassifierProxy()


@router.get("/status", response_model=ClassifierStatusResponse, response_model_exclude_unset=True)
@guest_rate_limit()
async def classifier_status(
    request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)
) -> ClassifierStatusResponse:
    """Return the status of the bird classifier model."""
    status = await classifier_service.collect_status()
    status["personalized_rerank_enabled"] = bool(getattr(settings.classification, "personalized_rerank_enabled", False))
    status["personalization_min_feedback_tags"] = personalization_service.min_feedback_tags
    status["personalization_feedback_rows"] = 0
    status["personalization_manual_feedback_rows"] = 0
    status["personalization_video_feedback_rows"] = 0
    status["personalization_video_feedback_weight"] = personalization_service.video_consensus_weight
    status["personalization_active_camera_models"] = 0

    try:
        status.update(await personalization_service.get_status_summary())
    except Exception as exc:
        log.warning("Failed to load personalization status summary", error=safe_error_message(exc))

    return ClassifierStatusResponse.model_validate(status if auth.is_owner else visitor_classifier_status(status))


@router.get("/provider-validation", response_model=ProviderValidationStatus)
async def provider_validation_status(_auth: AuthContext = Depends(require_owner)) -> ProviderValidationStatus:
    """Owner-visible progress of the once-per-runtime accelerator recovery check."""
    return ProviderValidationStatus.model_validate(provider_revalidation.status())


@router.get("/labels", response_model=ClassifierLabelsResponse)
@guest_rate_limit()
async def classifier_labels(request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)):
    """Return the list of species labels from the classifier model."""
    return {"labels": classifier_service.labels}


@router.get("/wildlife/status", response_model=dict[str, JsonValue])
@guest_rate_limit()
async def wildlife_classifier_status(
    request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)
) -> dict[str, JsonValue]:
    """Return the status of the wildlife classifier model."""
    return classifier_service.get_wildlife_status()


@router.get("/wildlife/labels", response_model=ClassifierLabelsResponse)
@guest_rate_limit()
async def wildlife_classifier_labels(request: Request, auth: AuthContext = Depends(get_auth_context_with_legacy)):
    """Return the list of labels from the wildlife classifier model."""
    return {"labels": classifier_service.get_wildlife_labels()}


@router.get("/debug", response_model=dict[str, JsonValue])
async def bird_classifier_debug(_auth: AuthContext = Depends(require_owner)) -> dict[str, JsonValue]:
    """Debug endpoint to inspect bird model details. Owner only."""
    if getattr(classifier_service, "_image_execution_mode", "in_process") == "subprocess":
        return {
            "mode": "subprocess",
            "message": "Direct bird runtime inspection is unavailable in subprocess mode",
            "status": await classifier_service.collect_status(),
        }

    import numpy as np
    from PIL import Image

    try:
        bird = classifier_service._models.get("bird")

        if not bird or not bird.loaded:
            return {"error": "Bird model not loaded"}

        input_details = bird.input_details[0]
        output_details = bird.output_details[0]

        # Create a simple test image
        target_height, target_width = input_details["shape"][1], input_details["shape"][2]
        test_img = Image.new("RGB", (target_width, target_height), color=(100, 150, 200))

        # Prepare input based on model dtype
        if input_details["dtype"] == np.uint8:
            img_array = np.array(test_img, dtype=np.uint8)
        else:
            img_array = np.array(test_img, dtype=np.float32)
            img_array = (img_array - 127.0) / 128.0
        img_array = np.expand_dims(img_array, axis=0)

        # Run inference
        bird.interpreter.set_tensor(input_details["index"], img_array)
        bird.interpreter.invoke()
        raw_output = bird.interpreter.get_tensor(output_details["index"])

        # Get stats on raw output
        raw_squeezed = np.squeeze(raw_output).astype(np.float32)

        result = {
            "model_name": "bird",
            "input_dtype": str(input_details["dtype"]),
            "input_shape": [int(x) for x in input_details["shape"]],
            "output_dtype": str(output_details["dtype"]),
            "output_shape": [int(x) for x in output_details["shape"]],
            "raw_output_min": float(raw_squeezed.min()),
            "raw_output_max": float(raw_squeezed.max()),
            "raw_output_sum": float(raw_squeezed.sum()),
            "raw_output_mean": float(raw_squeezed.mean()),
            "top_5_raw_indices": [int(x) for x in raw_squeezed.argsort()[-5:][::-1]],
            "top_5_raw_values": [float(raw_squeezed[i]) for i in raw_squeezed.argsort()[-5:][::-1]],
            "labels_count": len(bird.labels),
        }

        # Check quantization params
        qp = output_details.get("quantization_parameters")
        if qp:
            result["quant_scales"] = [float(x) for x in qp.get("scales", [])] if qp.get("scales") is not None else None
            result["quant_zero_points"] = (
                [int(x) for x in qp.get("zero_points", [])] if qp.get("zero_points") is not None else None
            )

        # Also check legacy quantization tuple
        legacy_q = output_details.get("quantization")
        if legacy_q:
            result["legacy_quantization"] = str(legacy_q)

        # Dequantize if uint8
        if output_details["dtype"] == np.uint8:
            scales = qp.get("scales") if qp else None
            zero_points = qp.get("zero_points") if qp else None
            if scales is not None and len(scales) > 0:
                scale = scales[0]
                zero_point = zero_points[0] if zero_points is not None and len(zero_points) > 0 else 0
                dequant = (raw_squeezed - zero_point) * scale
                result["dequant_method"] = f"(x - {zero_point}) * {scale}"
            else:
                dequant = raw_squeezed / 255.0
                result["dequant_method"] = "x / 255.0"
            result["dequant_min"] = float(dequant.min())
            result["dequant_max"] = float(dequant.max())
            result["dequant_sum"] = float(dequant.sum())
            result["top_5_dequant_values"] = [float(dequant[i]) for i in raw_squeezed.argsort()[-5:][::-1]]

        return result
    except Exception:
        log.exception("Bird classifier diagnostic failed")
        return {"error": "Bird classifier diagnostic failed. See server logs for details."}


@router.post("/test", response_model=ClassifierTestResponse)
async def test_bird_classifier(
    image: UploadFile = File(...), _auth: AuthContext = Depends(require_owner)
) -> dict[str, object]:
    """Test bird classifier with an uploaded image. Owner only."""
    try:
        pil_image = await _decode_upload(image)
        results = await classifier_service.classify_async_background(pil_image, input_context={"is_cropped": False})

        return {"status": "ok", "image_size": pil_image.size, "image_mode": pil_image.mode, "results": results}
    except HTTPException:
        raise
    except Exception:
        log.exception("Bird classifier test failed")
        return {"error": "Bird classifier test failed. See server logs for details."}


@router.post("/classify", response_model=ImageClassificationResponse)
async def classify_image(
    image: UploadFile = File(...),
    top_n: int = Query(default=10, ge=1, le=50),
    auth: AuthContext = Depends(require_owner),
) -> ImageClassificationResponse | dict[str, str]:
    """Classify an uploaded image through the full pipeline and return rich diagnostics.

    Returns top-N predictions with scores, inference timing, active provider,
    and model metadata. Useful for validating model accuracy and pipeline health.
    Owner only.
    """
    import time as _time

    try:
        pil_image = await _decode_upload(image, convert_rgb=True)
    except HTTPException:
        raise
    except Exception as e:
        return {"status": "error", "error": f"Failed to decode image: {e}"}

    status = await classifier_service.collect_status()
    active_model_id = status.get("effective_model_id") or status.get("active_model_id")
    inference_backend = status.get("inference_backend")
    active_provider = status.get("active_provider")

    t0 = _time.perf_counter()
    try:
        results = await classifier_service.classify_async_background(pil_image, input_context={"is_cropped": False})
    except Exception as e:
        log.exception("Test inference failed")
        return {"status": "error", "error": str(e)}
    inference_ms = round((_time.perf_counter() - t0) * 1000, 1)

    return {
        "status": "ok",
        "model_id": active_model_id,
        "inference_backend": inference_backend,
        "active_provider": active_provider,
        "inference_ms": inference_ms,
        "image_size": list(pil_image.size),
        "predictions": [
            {"rank": i + 1, "label": r.get("label", ""), "score": round(float(r.get("score", 0)), 6)}
            for i, r in enumerate((results or [])[:top_n])
        ],
    }


@router.post("/probe", response_model=dict[str, JsonValue])
async def probe_bird_classifier_runtime(
    device: str = Query(default="GPU"),
    synthetic_image: bool = Query(default=False),
    image: UploadFile | None = File(default=None),
    auth: AuthContext = Depends(require_owner),
) -> dict[str, JsonValue]:
    """Run one explicit OpenVINO bird-model probe and return runtime diagnostics. Owner only."""
    if image is None and not synthetic_image:
        raise HTTPException(status_code=400, detail="Provide an image upload or set synthetic_image=true")

    pil_image = None
    if image is not None:
        pil_image = await _decode_upload(image)

    try:
        return await asyncio.to_thread(
            classifier_service.probe_bird_runtime,
            device=device,
            image=pil_image,
            synthetic_image=synthetic_image,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=safe_error_message(exc)) from exc


@router.get("/wildlife/debug", response_model=dict[str, JsonValue])
async def wildlife_classifier_debug(_auth: AuthContext = Depends(require_owner)) -> dict[str, JsonValue]:
    """Debug endpoint to inspect wildlife model details and test classification. Owner only."""
    import numpy as np
    from PIL import Image

    try:
        wildlife = classifier_service._get_wildlife_model()

        if not wildlife or not wildlife.loaded:
            return {"error": "Wildlife model not loaded"}

        input_details = wildlife.input_details[0]
        output_details = wildlife.output_details[0]

        # Create a simple test image (solid red)
        test_img = Image.new("RGB", (224, 224), color=(255, 0, 0))
        img_array = np.array(test_img, dtype=np.uint8)
        img_array = np.expand_dims(img_array, axis=0)

        # Run inference
        wildlife.interpreter.set_tensor(input_details["index"], img_array)
        wildlife.interpreter.invoke()
        raw_output = wildlife.interpreter.get_tensor(output_details["index"])

        # Get stats on raw output
        raw_squeezed = np.squeeze(raw_output)

        result = {
            "input_dtype": str(input_details["dtype"]),
            "input_shape": [int(x) for x in input_details["shape"]],
            "output_dtype": str(output_details["dtype"]),
            "output_shape": [int(x) for x in output_details["shape"]],
            "raw_output_min": float(raw_squeezed.min()),
            "raw_output_max": float(raw_squeezed.max()),
            "raw_output_mean": float(raw_squeezed.mean()),
            "top_5_raw_indices": [int(x) for x in raw_squeezed.argsort()[-5:][::-1]],
            "top_5_raw_values": [float(raw_squeezed[i]) for i in raw_squeezed.argsort()[-5:][::-1]],
            "labels_count": len(wildlife.labels),
        }

        # Check quantization params
        qp = output_details.get("quantization_parameters")
        if qp:
            result["quant_scales"] = [float(x) for x in qp.get("scales", [])] if qp.get("scales") is not None else None
            result["quant_zero_points"] = (
                [int(x) for x in qp.get("zero_points", [])] if qp.get("zero_points") is not None else None
            )

        # Also check legacy quantization tuple
        legacy_q = output_details.get("quantization")
        if legacy_q:
            result["legacy_quantization"] = str(legacy_q)

        return result
    except Exception:
        log.exception("Wildlife classifier diagnostic failed")
        return {"error": "Wildlife classifier diagnostic failed. See server logs for details."}


@router.post("/wildlife/test", response_model=ClassifierTestResponse)
async def test_wildlife_classifier(
    image: UploadFile = File(...), _auth: AuthContext = Depends(require_owner)
) -> dict[str, object]:
    """Test wildlife classifier with an uploaded image. Owner only."""
    try:
        pil_image = await _decode_upload(image)
        results = await classifier_service.classify_wildlife_async(pil_image, input_context={"is_cropped": False})

        return {"status": "ok", "image_size": pil_image.size, "image_mode": pil_image.mode, "results": results}
    except HTTPException:
        raise
    except Exception as e:
        log.exception("Validation inference failed")
        return {"error": str(e)}


@router.post("/wildlife/download", response_model=ClassifierDownloadResponse)
async def download_wildlife_model(auth: AuthContext = Depends(require_owner)):
    """Download EfficientNet-Lite4 for wildlife/animal classification. Owner only.

    Uses EfficientNet-Lite4 trained on ImageNet-1000 classes.
    - Input: 300x300 RGB float32, normalized to [-1, 1]
    - Output: 1000 ImageNet classes
    - Model size: ~50MB
    """
    import httpx

    # EfficientNet-Lite4 - well-documented, reliable model
    MODEL_TAR_URL = "https://storage.googleapis.com/cloud-tpu-checkpoints/efficientnet/lite/efficientnet-lite4.tar.gz"
    LABELS_URL = "https://storage.googleapis.com/download.tensorflow.org/data/ImageNetLabels.txt"

    # Use persistent /data/models directory
    models_dir = Path("/data/models")
    model_path = models_dir / settings.classification.wildlife_model
    labels_path = models_dir / settings.classification.wildlife_labels
    await asyncio.to_thread(_prepare_download_paths, models_dir, model_path, labels_path, replace=True)

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=300.0) as client:
            # Download the EfficientNet-Lite4 tar.gz archive
            log.info("Downloading EfficientNet-Lite4 model (~50MB)...")
            model_response = await client.get(MODEL_TAR_URL, headers=headers)
            model_response.raise_for_status()

            content = model_response.content
            log.info("Downloaded archive", size_mb=len(content) / (1024 * 1024))

            tflite_content = await asyncio.to_thread(_extract_tflite, content)

            if tflite_content is None:
                raise Exception("No TFLite model found in archive")

            await asyncio.to_thread(_write_download, model_path, tflite_content)
            log.info("Wildlife model saved", path=str(model_path))

            # Download ImageNet labels
            log.info("Downloading ImageNet labels...")
            labels_response = await client.get(LABELS_URL, headers=headers)
            labels_response.raise_for_status()

            # ImageNet labels file has 1001 classes (background at index 0)
            lines = labels_response.text.strip().split("\n")
            all_labels = [line.strip() for line in lines if line.strip()]

            # Skip background class for EfficientNet which outputs 1000 classes
            if all_labels and all_labels[0].lower() == "background":
                processed_labels = all_labels[1:]
                log.info("Skipped background label, using 1000 ImageNet classes")
            else:
                processed_labels = all_labels

            await asyncio.to_thread(_write_download, labels_path, "\n".join(processed_labels) + "\n")

            # Reload the classifier service to pick up the new model
            await classifier_service.reload_wildlife_model()

            log.info(
                "Wildlife model downloaded and ready",
                labels_count=len(processed_labels),
                model_size_mb=len(tflite_content) / (1024 * 1024),
            )
            return {
                "status": "ok",
                "message": f"Downloaded EfficientNet-Lite4 with {len(processed_labels)} labels",
                "labels_count": len(processed_labels),
                "model": "EfficientNet-Lite4",
                "input_size": "300x300",
            }

    except httpx.HTTPStatusError as e:
        log.error("Failed to download wildlife model - HTTP error", status=e.response.status_code)
        return {"status": "error", "message": f"HTTP {e.response.status_code}: Download failed"}
    except Exception as e:
        log.error("Failed to download wildlife model", error=safe_error_message(e))
        return {"status": "error", "message": str(e)}


@router.post("/download", response_model=ClassifierDownloadResponse)
async def download_default_model(auth: AuthContext = Depends(require_owner)):
    """Download the checksum-pinned default bird classifier model. Owner only.

    Output labels for the bundled MobileNet classifier come from the versioned
    species catalogue rather than a separate `labels.txt` download.
    """
    import hashlib
    import httpx

    from app.services.catalogue_labels import catalogue_labels_for_model
    from app.services.model_manager import model_manager
    from app.services.native_crash_quarantine import artifact_digest

    meta = model_manager._get_registry_model_meta("mobilenet_v2_birds") or {}
    model_url = str(
        meta.get("download_url")
        or "https://raw.githubusercontent.com/google-coral/test_data/104342d2d3480b3e66203073dac24f4e2dbb4c41/mobilenet_v2_1.0_224_inat_bird_quant.tflite"
    )
    expected_sha256 = (
        str(meta.get("sha256") or "350fcd8cf1df1560060d464595dfed8b174b05792788052896004848d9ad04f9").strip().lower()
    )

    catalogue_labels = await asyncio.to_thread(catalogue_labels_for_model, expected_sha256)
    if not catalogue_labels:
        log.warning(
            "Refusing default model download without verified species catalogue mapping",
            model_sha256=expected_sha256,
        )
        return {
            "status": "error",
            "message": "Species catalogue output mapping for mobilenet_v2_birds is unavailable. Refresh or restore species_catalog.db before downloading.",
        }

    # Use persistent /data/models directory
    models_dir = Path("/data/models")
    model_path = models_dir / "model.tflite"

    # Check if model already exists and matches the pinned registry checksum
    if await asyncio.to_thread(_prepare_download_paths, models_dir, model_path):
        existing_sha256 = await asyncio.to_thread(artifact_digest, str(model_path))
        if not expected_sha256 or (existing_sha256 and existing_sha256.strip().lower() == expected_sha256):
            log.info("Model already exists and checksum verified, skipping download", path=str(model_path))
            return {
                "status": "ok",
                "message": "Model already downloaded",
                "path": str(model_path),
                "labels_count": len(catalogue_labels),
            }
        log.warning(
            "Existing default model failed checksum verification, re-downloading",
            path=str(model_path),
            expected_sha256=expected_sha256,
            actual_sha256=existing_sha256,
        )

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/octet-stream, */*",
    }

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=120.0) as client:
            log.info("Downloading pinned default bird model", url=model_url)
            model_response = await client.get(model_url, headers=headers)
            model_response.raise_for_status()

            content = model_response.content
            if content[:4] == b"<htm" or content[:4] == b"<!DO" or len(content) < 1000:
                raise ValueError("Downloaded content is not a valid TFLite model")

            actual_sha256 = hashlib.sha256(content).hexdigest()
            if expected_sha256 and actual_sha256 != expected_sha256:
                raise ValueError(f"Checksum mismatch for model.tflite: expected {expected_sha256}, got {actual_sha256}")

            await asyncio.to_thread(_write_download, model_path, content)
            log.info("Default bird model downloaded and checksum-verified", size=len(content), sha256=actual_sha256)

        await classifier_service.reload_bird_model()

        log.info("Model downloaded and loaded successfully", labels_count=len(catalogue_labels))
        return {
            "status": "ok",
            "message": f"Downloaded model with {len(catalogue_labels)} species",
            "labels_count": len(catalogue_labels),
            "path": str(model_path),
        }
    except httpx.HTTPStatusError as e:
        log.error("Failed to download model - HTTP error", status=e.response.status_code, url=str(e.request.url))
        return {"status": "error", "message": f"HTTP {e.response.status_code}: Failed to download from {e.request.url}"}
    except Exception as e:
        log.error("Failed to download model", error=safe_error_message(e))
        return {"status": "error", "message": str(e)}
