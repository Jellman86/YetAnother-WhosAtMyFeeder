"""Explicit owner suggestions, with supervised inference subordinate to birds."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import sqlite3
import sys
import time
from typing import Literal

import aiofiles
from fastapi import HTTPException
import httpx
import pycountry
import structlog

from app.models.inference_execution import InferenceExecution
from app.config import settings
from app.database import get_db
from app.models.garden import (
    GardenIdentification,
    GardenIdentificationStatus,
    GardenIdentifyRequest,
    GardenModelStatus,
    GardenPhotoCheckRequest,
    GardenPhotoCheck,
    GardenPhotoMass,
    GardenProvider,
    GardenSecondOpinionCandidate,
    GardenSecondOpinionRequest,
    GardenSecondOpinionResponse,
    GardenVariant,
)
from app.repositories.garden_catalog import GardenCatalog, taxon_identity
from app.repositories.garden_repository import GardenRepository
from app.services.classifier_service import garden_inference_pressure
from app.services.frigate_client import frigate_client
from app.services import garden_motion_privacy
from app.services.garden_capture_service import garden_capture_service
from app.services.garden_model_runtime import digest
from app.services.model_activity import model_activity
from app.services.garden_visitors import GardenPolicy, Taxon, decide_prediction
from app.services.garden_worker_supervisor import (
    GardenBusy,
    GardenCleanupFailed,
    GardenWarmWorker,
    finish_despite_cancellation,
    worker_failure_fields,
)
from app.services.model_manager import MODELS_DIR
from app.utils.api_datetime import utc_naive_now
from app.utils.frigate_coordinates import normalized_frigate_video_hint

log = structlog.get_logger()
MODEL_SIZES = {"4.0.3a": 223998782, "4.0.3b": 223999179}
# Providers that run on the host CPU; any other provider holds an accelerator bird inference may need.
CPU_PROVIDERS = frozenset({"cpu", "intel_cpu"})
MODEL_BASE_URL = "https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/releases/download/models"


@asynccontextmanager
async def _downloading(variant: str) -> AsyncIterator[None]:
    """Reports the model as downloading for as long as its file is being fetched."""
    with model_activity.working(f"garden-speciesnet-{variant}", "downloading"):
        yield


def normalize_country(value: str | None) -> str | None:
    name = " ".join((value or "").split())
    name = {"uk": "GBR", "great britain": "GBR"}.get(name.casefold(), name)
    if not name:
        return None
    try:
        return pycountry.countries.lookup(name).alpha_3
    except LookupError:
        return None


def _has_recovered_cpu(pool: dict) -> bool:
    state = pool.get("native_cpu_recovery")
    if not isinstance(state, dict):
        return False
    runtime = state.get("runtime")
    if not isinstance(runtime, dict):
        return False
    model_id = state.get("model_id")
    return (
        state.get("status") == "degraded"
        and state.get("reason") == "native_crash_same_model_cpu"
        and state.get("recovered") is True
        and isinstance(model_id, str)
        and bool(model_id)
        and runtime.get("model_id") == model_id
        and isinstance(runtime.get("model_sha256"), str)
        and bool(runtime.get("model_sha256"))
        and runtime.get("active_provider") in {"cpu", "intel_cpu", "tflite"}
    )


def bird_work_pending(status: dict | None) -> bool:
    if status is None:
        return True
    if any(
        status.get(priority, {}).get(key, 0) for priority in ("live", "background") for key in ("queued", "running")
    ):
        return True
    if status.get("native_work_pending"):
        return True
    if not all(isinstance(status.get(priority), dict) for priority in ("live", "background")):
        return True
    return any(
        pool.get("busy")
        or pool.get("circuit_open")
        or (pool.get("last_exit_reason") == "native_runtime_quarantined" and not _has_recovered_cpu(pool))
        or (pool.get("last_runtime_recovery") or {}).get("status") in {"recovering", "failed"}
        for pool in status.get("worker_pools", {}).values()
        if isinstance(pool, dict)
    )


class GardenIdentificationService:
    def __init__(self) -> None:
        self.catalog = GardenCatalog()
        self.models = Path(MODELS_DIR) / "garden"
        self.busy = False
        self.error: str | None = None
        # A saved candidate's check can start once the slot is free; the motion scan yields it.
        self.check_due = False
        # When each camera's checks last progressed (monotonic): a check finished or none was due.
        self.check_progress: dict[str, float] = {}
        self._photo_review_generation = 0
        self.automatic_message = "Automatic checks wait for an enabled Garden camera and idle bird inference."
        self.worker = GardenWarmWorker(
            "app.services.garden_worker",
            b"GARDEN_RESULT:",
            release=lambda: bird_work_pending(garden_inference_pressure()),
            on_stuck=self._worker_stuck,
        )

    def _worker_stuck(self) -> None:
        self.error = "Garden worker did not stop. Restart the application before running more Garden work."

    async def stop(self) -> None:
        await self.worker.stop()

    async def check_already_due(self) -> bool:
        return self.check_due

    async def settle_worker(self, next_check_due: Callable[[], Awaitable[bool]]) -> None:
        """Run before the Garden slot is released: an accelerator model leaves its device and has exited.

        Bird admission does not wait for Garden, so the device must be free once Garden yields.
        The one exception keeps a burst of automatic checks fast: while birds are idle and
        another check is already due, the model stays loaded for it. CPU workers keep their
        idle and bird-pending release.
        """
        binding = self.worker.key
        if not isinstance(binding, tuple) or binding[3] in CPU_PROVIDERS:
            return
        keep = False
        try:
            keep = not bird_work_pending(garden_inference_pressure()) and await next_check_due()
        finally:
            # Anything short of a confirmed reason to stay warm frees the device first:
            # a cancelled or failed question about the next check still releases the slot.
            if not keep:
                await finish_despite_cancellation(self._retire_accelerator())

    async def _retire_accelerator(self) -> None:
        try:
            await self.worker.retire("accelerator_yielded")
        except GardenCleanupFailed:
            self._worker_stuck()

    async def initialize(self) -> None:
        try:
            await asyncio.to_thread(self.catalog.initialize)
        except (OSError, ValueError, sqlite3.Error) as error:
            # Optional garden data must not take bird readiness down with it.
            # status() reports catalogue availability and inference fails closed.
            log.warning("garden_catalogue_unavailable", error_type=type(error).__name__)

    def model_path(self, variant: str) -> Path:
        if variant not in MODEL_SIZES:
            raise ValueError("Unsupported garden model")
        return self.models / f"speciesnet-{variant}.onnx"

    async def status(self) -> GardenIdentificationStatus:
        ready = True
        try:
            await asyncio.to_thread(self.catalog.load)
        except (OSError, ValueError, sqlite3.Error):
            ready = False

        def installed(variant: str) -> bool:
            try:
                return self.model_path(variant).stat().st_size == MODEL_SIZES[variant]
            except OSError:
                return False

        models = await asyncio.to_thread(
            lambda: [
                GardenModelStatus(variant=v, installed=installed(v), size_bytes=size) for v, size in MODEL_SIZES.items()
            ]
        )
        from app.services.garden_automatic_runtime import candidate_providers

        async with get_db() as db:
            latest = await GardenRepository(db).latest_automatic_check()
            saved_crops = await GardenRepository(db).crop_storage()
        execution = latest.execution if latest else None
        if latest and execution is None and latest.variant and latest.devices:
            device = latest.devices[0].split(".")[0]
            provider = {
                "NPU": "intel_npu",
                "GPU": "intel_gpu",
                "CPU": "intel_cpu",
                "CPUExecutionProvider": "cpu",
                "CUDAExecutionProvider": "cuda",
            }.get(device)
            if provider:
                execution = InferenceExecution(
                    model_id="garden-speciesnet-" + latest.variant,
                    provider=provider,
                    devices=latest.devices[:8],
                    checked_at=latest.checked_at
                    if latest.checked_at.endswith("Z") or "+" in latest.checked_at
                    else latest.checked_at + "Z",
                )
        llm_ready = bool(settings.llm.enabled and settings.llm.api_key)
        llm_model = str(settings.llm.model or "").strip()
        llm_provider = str(settings.llm.provider or "").strip()
        llm_label = (
            f"{llm_provider} · {llm_model}" if llm_ready and llm_model else (llm_provider if llm_ready else None)
        )
        return GardenIdentificationStatus(
            preferred_provider=candidate_providers()[0],
            last_execution=execution,
            country=normalize_country(settings.location.country),
            catalogue_ready=ready,
            busy=self.busy,
            models=models,
            error=self.error,
            saved_crops=saved_crops,
            automatic_message=self.automatic_message,
            llm_ready=llm_ready,
            llm_label=llm_label,
        )

    async def install(self, variant: str) -> GardenIdentificationStatus:
        if self.busy:
            raise HTTPException(409, "Another garden operation is running")
        self.busy = True
        try:
            await self.ensure_model(variant)
        finally:
            self.busy = False
        return await self.status()

    async def ensure_model(self, variant: str) -> None:
        """Install under the caller's shared Garden admission slot."""
        path = self.model_path(variant)
        staging: Path | None = None
        try:
            bundle = await asyncio.to_thread(self.catalog.load)
            expected = bundle["model_sha256"][variant]
            verified = await asyncio.to_thread(path.is_file) and await asyncio.to_thread(digest, path) == expected
            if not verified:
                await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
                descriptor, temporary = await asyncio.to_thread(tempfile.mkstemp, prefix=".garden-", dir=path.parent)
                os.close(descriptor)
                staging = Path(temporary)
                checksum = hashlib.sha256()
                size = 0
                async with (
                    asyncio.timeout(180),
                    httpx.AsyncClient(follow_redirects=True, timeout=60) as client,
                    _downloading(variant),
                ):
                    async with client.stream("GET", f"{MODEL_BASE_URL}/speciesnet-{variant}.onnx") as response:
                        response.raise_for_status()
                        async with aiofiles.open(staging, "wb") as output:
                            async for chunk in response.aiter_bytes(1024 * 1024):
                                size += len(chunk)
                                if size > MODEL_SIZES[variant]:
                                    raise ValueError("Garden model exceeds its declared size")
                                checksum.update(chunk)
                                await output.write(chunk)
                if size != MODEL_SIZES[variant] or checksum.hexdigest() != expected:
                    raise ValueError("Garden model checksum mismatch")
                await asyncio.to_thread(os.replace, staging, path)
        except (OSError, ValueError, TimeoutError, sqlite3.Error, httpx.HTTPError) as error:
            log.warning("garden_model_install_failed", error_type=type(error).__name__)
            raise HTTPException(503, "Garden model could not be downloaded and verified. Try again.") from error
        finally:
            if staging is not None:
                await asyncio.to_thread(staging.unlink, missing_ok=True)

    async def review(self, capture_id: str, action: str) -> None:
        capture = await garden_capture_service.get(capture_id)
        image_hash = None
        if action == "accept":
            suggestion = capture.identification
            if capture.status != "confirmed" or capture.camera not in settings.frigate.garden_cameras or not suggestion:
                raise HTTPException(409, "Confirm animal presence on an enabled garden camera first")
            image = await garden_capture_service.snapshot(capture_id)
            image_hash = hashlib.sha256(image).hexdigest()
            if suggestion.image_sha256 != image_hash:
                raise HTTPException(
                    409, "The photo changed. Request a new suggestion before confirming identification."
                )
        async with get_db() as db:
            changed = await GardenRepository(db).review_identification(
                capture_id,
                "accepted" if action == "accept" else "dismissed",
                expected_image_sha256=image_hash,
                expected=capture.identification,
            )
        if not changed:
            raise HTTPException(409, "No reviewable identification. Refresh the capture first.")

    def invalidate_photo_checks(self) -> None:
        """An owner review invalidates in-flight advice, including review/restore cycles."""
        self._photo_review_generation += 1

    async def check_photo(self, capture_id: str, request: GardenPhotoCheckRequest) -> GardenPhotoCheck:
        if self.error:
            raise HTTPException(503, self.error)
        if self.busy:
            raise HTTPException(409, "Another garden operation is running")
        self.busy = True
        privacy_generation = garden_motion_privacy.generation
        review_generation = self._photo_review_generation
        try:
            return await self._check_photo(capture_id, request, privacy_generation, review_generation)
        except GardenBusy as error:
            raise HTTPException(409, str(error)) from error
        except GardenCleanupFailed as error:
            self.error = "Garden worker did not stop. Garden checks are unavailable until the application restarts."
            raise HTTPException(503, self.error) from error
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, TimeoutError, sqlite3.Error) as error:
            log.warning("garden_photo_check_failed", error_type=type(error).__name__, **worker_failure_fields(error))
            raise HTTPException(
                503, "The photo check failed. Check the installed crop model and provider, then retry."
            ) from error
        finally:
            try:
                await self.settle_worker(self.check_already_due)
            finally:
                self.busy = False

    async def _check_photo(
        self,
        capture_id: str,
        request: GardenPhotoCheckRequest,
        privacy_generation: int,
        review_generation: int,
    ) -> GardenPhotoCheck:
        capture = await garden_capture_service.get(capture_id)
        source = capture.motion_source
        if (
            capture.status != "pending"
            or not capture.has_snapshot
            or source is None
            or capture.camera not in settings.frigate.garden_cameras
            or source.camera != capture.camera
        ):
            raise HTTPException(
                409, "Photo checks require an available pending motion photo on an enabled garden camera"
            )
        if source.image_sha256 != request.image_sha256:
            raise HTTPException(409, "The displayed photo changed. Refresh before checking it.")
        image = await garden_capture_service.snapshot(capture_id)
        if hashlib.sha256(image).hexdigest() != request.image_sha256:
            raise HTTPException(409, "The displayed photo changed. Refresh before checking it.")
        bundle = await asyncio.to_thread(self.catalog.load)
        path = self.model_path("4.0.3a")
        if not await asyncio.to_thread(path.is_file):
            raise HTTPException(409, "Download the tracked-crop garden model first")

        def blocked() -> bool:
            return (
                garden_motion_privacy.generation != privacy_generation
                or self._photo_review_generation != review_generation
                or capture.camera not in settings.frigate.garden_cameras
                or bird_work_pending(garden_inference_pressure())
            )

        payload = {
            "mode": "preview",
            "variant": "4.0.3a",
            "model": str(path),
            "model_sha256": bundle["model_sha256"]["4.0.3a"],
            "package_sha256": bundle["package_sha256"],
            "provider": request.provider,
            "box": list(source.box_xywh),
        }
        native = await self._run_photo_worker(image, payload, blocked)
        if native.get("package_sha256") != bundle["package_sha256"]:
            raise ValueError("Photo check package differs from the requested catalogue")
        preview = native["preview"]
        mass = GardenPhotoMass.model_validate(preview["mass"])
        suggestion = preview["suggestion"]
        if suggestion not in {"bird", "mammal", "uncertain", "human_rejected"}:
            raise ValueError("Invalid photo check suggestion")
        if type(preview.get("human_winner")) is not bool:
            raise ValueError("Photo check omitted its human-winner decision")
        human_evidence = (
            preview["human_winner"] or mass.human >= GardenPolicy().human_threshold or suggestion == "human_rejected"
        )
        if not human_evidence and suggestion in {"bird", "mammal"} and getattr(mass, suggestion) < 0.8:
            raise ValueError("Photo check suggestion conflicts with complete probability mass")
        devices = native["devices"]
        expected = {
            "cpu": "CPUExecutionProvider",
            "cuda": "CUDAExecutionProvider",
            "intel_cpu": "CPU",
            "intel_gpu": "GPU",
            "intel_npu": "NPU",
        }[request.provider]
        if (
            not isinstance(devices, list)
            or not devices
            or len(devices) > 8
            or any(not isinstance(device, str) for device in devices)
            or devices[0].split(".")[0] != expected
            or (request.provider.startswith("intel_") and any(device.split(".")[0] != expected for device in devices))
        ):
            raise ValueError("Photo check did not execute the requested provider")
        frame_size = native["frame_size"]
        if (
            not isinstance(frame_size, (list, tuple))
            or len(frame_size) != 2
            or any(type(x) is not int or x <= 0 for x in frame_size)
        ):
            raise ValueError("Invalid photo check frame size")
        async with garden_motion_privacy.lock:
            current = await garden_capture_service.get(capture_id)
            current_image = await garden_capture_service.snapshot(capture_id)
            current_bundle = await asyncio.to_thread(self.catalog.load)
            if (
                blocked()
                or current.status != "pending"
                or not current.has_snapshot
                or current.camera != capture.camera
                or current.motion_source != source
                or hashlib.sha256(current_image).hexdigest() != request.image_sha256
                or current_bundle["package_sha256"] != bundle["package_sha256"]
                or current_bundle["model_sha256"]["4.0.3a"] != payload["model_sha256"]
            ):
                raise HTTPException(409, "The capture changed during the photo check. Refresh before trying again.")
            return GardenPhotoCheck(
                capture_id=capture_id,
                image_sha256=request.image_sha256,
                suggestion="unavailable" if human_evidence else suggestion,
                mass=None if human_evidence else mass,
                provider=request.provider,
                devices=devices,
                model_sha256=payload["model_sha256"],
                package_sha256=bundle["package_sha256"],
                box_xywh=source.box_xywh,
                frame_size=frame_size,
            )

    async def _run_photo_worker(self, image: bytes, payload: dict, blocked: Callable[[], bool]) -> dict:
        if len(image) > 16 * 1024 * 1024:
            raise ValueError("Garden snapshot exceeds the byte limit")
        if blocked():
            raise GardenBusy("The photo context changed or bird inference needs the hardware. Try again when idle.")
        temporary = await asyncio.to_thread(tempfile.mkdtemp, prefix="yawamf-garden-")
        try:
            image_path = Path(temporary) / "snapshot.jpg"
            async with aiofiles.open(image_path, "wb") as output:
                await output.write(image)
            payload = {**payload, "image": str(image_path)}
            if blocked():
                raise GardenBusy("The photo context changed or bird inference needs the hardware. Try again when idle.")
            # A warm worker serves only the exact model, variant and device it loaded.
            binding = (payload["model"], payload["model_sha256"], payload["variant"], payload["provider"])
            native = await self.worker.request(binding, payload, blocked, timeout_seconds=120)
        finally:
            import shutil

            pending_error = sys.exc_info()[1]
            cleanup = asyncio.create_task(asyncio.to_thread(shutil.rmtree, temporary))
            interrupted = False
            try:
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        interrupted = True
                cleanup.result()
            except OSError:
                if pending_error is None and not interrupted:
                    raise
                # An unreaped native worker must remain quarantined even if
                # deleting its private temporary image also fails.
                log.warning("garden_photo_temporary_cleanup_failed")
            if interrupted and pending_error is None:
                raise asyncio.CancelledError
        return native

    async def identify(self, capture_id: str, request: GardenIdentifyRequest) -> None:
        if self.error:
            raise HTTPException(503, self.error)
        if self.busy:
            raise HTTPException(409, "Another garden operation is running")
        self.busy = True
        try:
            await self._identify(capture_id, request)
        except GardenBusy as error:
            raise HTTPException(409, str(error)) from error
        except GardenCleanupFailed as error:
            self.error = (
                "Garden worker did not stop. Garden identification is unavailable until the application restarts."
            )
            raise HTTPException(503, self.error) from error
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, TimeoutError, sqlite3.Error) as error:
            log.warning("garden_identification_failed", error_type=type(error).__name__, **worker_failure_fields(error))
            raise HTTPException(
                503, "Garden identification failed on the selected provider. Check the model and provider, then retry."
            ) from error
        finally:
            try:
                await self.settle_worker(self.check_already_due)
            finally:
                self.busy = False

    async def _identify(self, capture_id: str, request: GardenIdentifyRequest) -> None:
        capture = await garden_capture_service.get(capture_id)
        if capture.camera not in settings.frigate.garden_cameras or capture.status != "confirmed":
            raise HTTPException(409, "Enable this garden camera and confirm animal presence first")
        if capture.identification and capture.identification.review == "accepted":
            raise HTTPException(409, "Dismiss the confirmed identification before requesting another suggestion")
        country = normalize_country(settings.location.country)
        if country is None:
            raise HTTPException(
                409,
                "Set a recognised country or ISO country code in Settings → Cameras & connection → Location first",
            )
        bundle = await asyncio.to_thread(self.catalog.load)
        path = self.model_path(request.variant)
        if not await asyncio.to_thread(path.is_file):
            raise HTTPException(409, "Download the selected garden model first")

        def blocked() -> bool:
            return bird_work_pending(garden_inference_pressure())

        if blocked():
            raise GardenBusy("Bird inference needs the hardware. Try again when it is idle.")
        event_label = capture.label
        if capture.motion_source:
            box = capture.motion_source.box_xywh if request.variant == "4.0.3a" else None
        else:
            event = await frigate_client.get_event(capture.frigate_event)
            if not event or event.get("camera") != capture.camera:
                raise HTTPException(404, "Frigate no longer has this capture")
            if event.get("false_positive") or event.get("label") in {"person", "human"}:
                async with get_db() as db:
                    await GardenRepository(db).block_capture(capture.id)
                raise HTTPException(404, "Garden capture no longer available")
            event_label = str(event.get("label", "")).lower()
            if event_label not in settings.frigate.garden_labels:
                raise HTTPException(409, "Frigate's current label is not an enabled garden animal")
            # REST data.box describes Frigate's representative snapshot in normalized XYWH.
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            box = normalized_frigate_video_hint(data.get("box")) if request.variant == "4.0.3a" else None
        if request.variant == "4.0.3a" and (box is None or box[0] + box[2] > 1 or box[1] + box[3] > 1):
            raise HTTPException(409, "A tracked snapshot crop is unavailable. Choose the whole-image model.")
        image = await garden_capture_service.snapshot(capture_id)
        payload = {
            "model": str(path),
            "model_sha256": bundle["model_sha256"][request.variant],
            "variant": request.variant,
            "provider": request.provider,
            "box": box,
        }
        native = await self._run_photo_worker(image, payload, blocked)
        result = identification_from_predictions(
            native["predictions"],
            bundle,
            policy=GardenPolicy(),
            country=country,
            variant=request.variant,
            provider=request.provider,
            devices=native["devices"],
            model_sha256=payload["model_sha256"],
            image_sha256=hashlib.sha256(image).hexdigest(),
            box=box,
            frame_size=native["frame_size"],
        )
        if result is None:
            async with get_db() as db:
                await GardenRepository(db).block_capture(capture.id)
            raise HTTPException(404, "Garden capture no longer available")
        if (
            normalize_country(settings.location.country) != country
            or capture.camera not in settings.frigate.garden_cameras
            or (not capture.motion_source and event_label not in settings.frigate.garden_labels)
        ):
            raise HTTPException(409, "Garden camera or location changed. Request a new suggestion.")
        async with get_db() as db:
            saved = await GardenRepository(db).save_identification(capture, result)
        if not saved:
            raise HTTPException(409, "The capture changed during identification. Refresh before trying again.")

    async def second_opinion(
        self,
        capture_id: str,
        request: GardenSecondOpinionRequest,
        *,
        language: str = "en",
    ) -> GardenSecondOpinionResponse:
        """Run an on-demand second opinion (SpeciesNet variant or configured vision LLM) without mutating the capture."""
        if request.source == "ai":
            return await self._second_opinion_ai(capture_id, language=language)
        if self.error:
            raise HTTPException(503, self.error)
        if self.busy:
            raise HTTPException(409, "Another garden operation is running")
        self.busy = True
        try:
            return await self._second_opinion_speciesnet(capture_id, request, language=language)
        except GardenBusy as error:
            raise HTTPException(409, str(error)) from error
        except GardenCleanupFailed as error:
            self.error = (
                "Garden worker did not stop. Garden identification is unavailable until the application restarts."
            )
            raise HTTPException(503, self.error) from error
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, TimeoutError, sqlite3.Error) as error:
            log.warning(
                "garden_second_opinion_failed",
                source=request.source,
                error_type=type(error).__name__,
                **worker_failure_fields(error),
            )
            raise HTTPException(
                503,
                "Garden second opinion failed on the selected model and provider. Check the model and retry.",
            ) from error
        finally:
            try:
                await self.settle_worker(self.check_already_due)
            finally:
                self.busy = False

    async def _second_opinion_speciesnet(
        self,
        capture_id: str,
        request: GardenSecondOpinionRequest,
        *,
        language: str = "en",
    ) -> GardenSecondOpinionResponse:
        started = time.perf_counter()
        capture = await garden_capture_service.get(capture_id)
        if capture.status not in {"pending", "confirmed"}:
            raise HTTPException(409, "Restore this capture before asking another model.")
        variant: GardenVariant = "4.0.3a" if request.source == "speciesnet_4.0.3a" else "4.0.3b"
        country = normalize_country(settings.location.country)
        bundle = await asyncio.to_thread(self.catalog.load)
        path = self.model_path(variant)
        if not await asyncio.to_thread(path.is_file):
            raise HTTPException(409, f"Download SpeciesNet {variant} first under Settings → Beta features.")

        def blocked() -> bool:
            return bird_work_pending(garden_inference_pressure())

        if blocked():
            raise GardenBusy("Bird inference needs the hardware. Try again when it is idle.")

        if capture.motion_source:
            box = capture.motion_source.box_xywh if variant == "4.0.3a" else None
        elif variant == "4.0.3a":
            event = await frigate_client.get_event(capture.frigate_event) if capture.frigate_event else None
            data = event.get("data") if isinstance(event, dict) and isinstance(event.get("data"), dict) else {}
            box = normalized_frigate_video_hint(data.get("box"))
        else:
            box = None

        if variant == "4.0.3a" and (box is None or box[0] + box[2] > 1 or box[1] + box[3] > 1):
            raise HTTPException(409, "A tracked animal crop box is unavailable. Try SpeciesNet 4.0.3b (whole photo).")

        image = await garden_capture_service.snapshot(capture_id)
        payload = {
            "model": str(path),
            "model_sha256": bundle["model_sha256"][variant],
            "variant": variant,
            "provider": request.provider,
            "box": box,
        }
        native = await self._run_photo_worker(image, payload, blocked)

        # Enforce person privacy even on non-mutating second opinions.
        check = identification_from_predictions(
            native["predictions"],
            bundle,
            policy=GardenPolicy(),
            country=country or "GBR",
            variant=variant,
            provider=request.provider,
            devices=native["devices"],
            model_sha256=payload["model_sha256"],
            image_sha256=hashlib.sha256(image).hexdigest(),
            box=box,
            frame_size=native["frame_size"],
        )
        if check is None:
            async with get_db() as db:
                await GardenRepository(db).block_capture(capture.id)
            raise HTTPException(404, "Garden capture no longer available")

        candidates = await asyncio.to_thread(
            _speciesnet_second_opinion_candidates,
            native["predictions"],
            bundle,
            self.catalog,
            language,
        )
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        model_label = f"SpeciesNet {variant} ({'crop' if variant == '4.0.3a' else 'whole photo'})"
        return GardenSecondOpinionResponse(
            capture_id=capture_id,
            source=request.source,
            model_label=model_label,
            devices=list(native.get("devices") or []),
            latency_ms=latency_ms,
            summary=None,
            candidates=candidates,
        )

    async def _second_opinion_ai(
        self,
        capture_id: str,
        *,
        language: str = "en",
    ) -> GardenSecondOpinionResponse:
        from app.services.ai_service import AIAnalysisError, ai_service

        started = time.perf_counter()
        if not settings.llm.enabled or not settings.llm.api_key:
            raise HTTPException(400, "AI analysis is disabled or has no API key configured in Settings → AI.")
        capture = await garden_capture_service.get(capture_id)
        if capture.status not in {"pending", "confirmed"}:
            raise HTTPException(409, "Restore this capture before asking AI.")

        snapshot_bytes = await garden_capture_service.snapshot(capture_id)
        crop_bytes = await _load_garden_crop_bytes(
            capture_id, snapshot_bytes, capture.motion_source.box_xywh if capture.motion_source else None
        )

        images: list[tuple[bytes, str]] = []
        if crop_bytes:
            images.append((crop_bytes, "image/jpeg"))
        images.append((snapshot_bytes, "image/jpeg"))

        country_name = str(settings.location.country or "").strip()
        location_line = f"Location country: {country_name}." if country_name else "Location country: unspecified."
        image_note = (
            "Image 1 is a close-up crop of the detected animal; Image 2 is the full camera frame for scale and context."
            if crop_bytes
            else "The attached image is the camera frame."
        )
        lang_hint = (
            f"Write the brief explanation in language code '{language}'." if language and language != "en" else ""
        )
        prompt = (
            "You are helping identify a wildlife or domestic garden animal captured on a backyard camera.\n"
            f"{location_line}\n"
            f"Camera: {capture.camera}. Observed at: {capture.observed_at}.\n"
            f"{image_note}\n"
            f"{lang_hint}\n"
            "1. In 2-4 concise sentences, describe the key visual features you see (body shape, coat/plumage, ears, tail, size relative to surroundings) and state the most likely species (or note if no animal is clearly visible).\n"
            "2. On the very last line, output EXACTLY:\n"
            "CANDIDATES: Common Name (Scientific Name) | Second Common Name (Scientific Name)\n"
            "List up to 3 most likely animal species in order of likelihood, or `CANDIDATES: none` if no animal can be identified."
        )

        result = await ai_service.analyze_images(prompt, images, feature="analysis")
        if isinstance(result, AIAnalysisError):
            raise HTTPException(result.http_status_hint or 502, result.message)
        if not isinstance(result, str) or not result.strip():
            raise HTTPException(502, "AI returned an empty response. Try again.")

        summary, raw_candidates = _parse_ai_garden_candidates(result)
        candidates = await asyncio.to_thread(_resolve_ai_candidates_in_catalog, raw_candidates, self.catalog, language)
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        llm_provider = str(settings.llm.provider or "AI").strip()
        llm_model = str(settings.llm.model or "").strip()
        model_label = f"{llm_provider} · {llm_model}" if llm_model else llm_provider
        return GardenSecondOpinionResponse(
            capture_id=capture_id,
            source="ai",
            model_label=model_label,
            devices=[],
            latency_ms=latency_ms,
            summary=summary,
            candidates=candidates,
        )


def identification_from_predictions(
    predictions: list,
    bundle: dict,
    *,
    policy: GardenPolicy,
    country: str,
    variant: GardenVariant,
    provider: GardenProvider,
    devices: list[str],
    model_sha256: str,
    image_sha256: str,
    box: tuple[float, float, float, float] | None,
    frame_size: tuple[int, int],
    review: Literal["unreviewed", "accepted"] = "unreviewed",
    automatic: bool = False,
) -> GardenIdentification | None:
    """Turn a worker's top five into a suggestion. None means person evidence: remove the capture."""
    outputs = [Taxon(v["id"], v["name"], tuple(v["ranks"])) for v in bundle["outputs"]]
    if (
        not isinstance(predictions, list)
        or len(predictions) != 5
        or any(not isinstance(item, list) or len(item) != 2 for item in predictions)
        or len({i for i, _ in predictions}) != 5
        or any(type(i) is not int or not 0 <= i < len(outputs) for i, _ in predictions)
    ):
        raise ValueError("Invalid garden worker output indices")
    decision = decide_prediction(
        [(outputs[i], score) for i, score in predictions],
        policy,
        country=country,
        taxonomy=[Taxon(v["id"], v["name"], tuple(v["ranks"])) for v in bundle["taxonomy"]],
        geofence=bundle["geofence"],
    )
    if decision.reason == "human_rejected":
        return None
    taxon = decision.taxon
    binding = bundle["bindings"].get(taxon.id) if taxon else None
    identity = taxon_identity({"name": taxon.name, "ranks": taxon.ranks}) if taxon else None
    return GardenIdentification(
        outcome="suggestion" if taxon and binding else "unknown",
        reason=decision.reason if not taxon or binding else "unresolved_identity",
        review=review if taxon and binding else "unreviewed",
        automatic=automatic and bool(taxon and binding),
        taxon_id=taxon.id if taxon else None,
        species_id=binding,
        name=taxon.name if taxon else None,
        rank=identity[1] if identity else None,
        score=decision.score if taxon else predictions[0][1],
        geofenced=decision.geofenced,
        country=country,
        variant=variant,
        provider=provider,
        devices=devices,
        model_sha256=model_sha256,
        package_sha256=bundle["package_sha256"],
        image_sha256=image_sha256,
        output_index=predictions[0][0],
        input_kind="tracked_crop" if box else "whole_image",
        box_xywh=box,
        frame_size=frame_size,
        identified_at=utc_naive_now().isoformat() + "Z",
    )


async def _load_garden_crop_bytes(
    capture_id: str,
    snapshot_bytes: bytes,
    box_xywh: tuple[float, float, float, float] | None,
) -> bytes | None:
    """Return a close-up JPEG of the Garden animal (saved crop first, else cropped from snapshot)."""
    async with get_db() as db:
        saved = await GardenRepository(db).crop_photo(capture_id)
    if saved:
        return saved
    if box_xywh is None:
        return None
    x, y, w, h = box_xywh
    if w <= 0 or h <= 0:
        return None

    def _crop() -> bytes | None:
        from PIL import Image

        with Image.open(io.BytesIO(snapshot_bytes)) as img:
            rgb = img.convert("RGB")
            iw, ih = rgb.size
            if iw <= 0 or ih <= 0:
                return None
            # Slight padding around the detection box helps vision LLMs read silhouette & surroundings.
            pad_x = w * 0.15
            pad_y = h * 0.15
            left = max(0, int((x - pad_x) * iw))
            top = max(0, int((y - pad_y) * ih))
            right = min(iw, int((x + w + pad_x) * iw))
            bottom = min(ih, int((y + h + pad_y) * ih))
            if right - left < 8 or bottom - top < 8:
                return None
            out = io.BytesIO()
            rgb.crop((left, top, right, bottom)).save(out, format="JPEG", quality=90)
            return out.getvalue()

    try:
        return await asyncio.to_thread(_crop)
    except Exception:
        return None


def _speciesnet_second_opinion_candidates(
    predictions: list,
    bundle: dict,
    catalog: GardenCatalog,
    language: str,
) -> list[GardenSecondOpinionCandidate]:
    """Turn raw top-N SpeciesNet predictions into ranked, owner-selectable animal candidates."""
    outputs = bundle.get("outputs") or []
    bindings = bundle.get("bindings") or {}
    candidates: list[GardenSecondOpinionCandidate] = []
    seen_keys: set[str] = set()
    for index, raw_score in predictions[:8]:
        if not isinstance(index, int) or not (0 <= index < len(outputs)):
            continue
        raw = outputs[index]
        raw_name = str(raw.get("name") or "").strip()
        if not raw_name or raw_name.casefold() in {"blank", "no cv result", "vehicle", "human", "person"}:
            continue
        identity = taxon_identity(raw)
        scientific_name = identity[0] if identity else None
        rank = identity[1] if identity else None
        binding = bindings.get(raw.get("id"))
        species_id: int | None = None
        display_name = raw_name
        if isinstance(binding, int) and binding > 0:
            try:
                owner_matches = catalog.owner_species(binding, language=language)
                if owner_matches:
                    species_id = owner_matches[0].species_id
                    display_name = owner_matches[0].name
                    scientific_name = owner_matches[0].scientific_name
            except Exception:
                species_id = None
        dedupe = f"id:{species_id}" if species_id else display_name.casefold()
        if dedupe in seen_keys:
            continue
        seen_keys.add(dedupe)
        score = max(0.0, min(1.0, float(raw_score))) if isinstance(raw_score, (int, float)) else None
        candidates.append(
            GardenSecondOpinionCandidate(
                name=display_name,
                scientific_name=scientific_name,
                species_id=species_id,
                score=score,
                rank=rank,
            )
        )
        if len(candidates) >= 5:
            break
    return candidates


_CANDIDATES_LINE_RE = re.compile(r"(?im)^\s*`?CANDIDATES\s*:\s*(.+?)`?\s*$")
_CANDIDATE_PAREN_RE = re.compile(r"^(.+?)\s*\(([^()]+)\)\s*$")


def _parse_ai_garden_candidates(raw_text: str) -> tuple[str, list[tuple[str, str | None]]]:
    """Split a vision LLM response into its human-readable summary and parsed (common, scientific) pairs."""
    text = raw_text.strip()
    matches = list(_CANDIDATES_LINE_RE.finditer(text))
    if not matches:
        return text, []
    last = matches[-1]
    summary = (text[: last.start()] + text[last.end() :]).strip()
    raw_list = last.group(1).strip().strip("`").strip()
    if not raw_list or raw_list.casefold() in {"none", "n/a", "unknown"}:
        return summary or text, []
    parsed: list[tuple[str, str | None]] = []
    for part in raw_list.split("|"):
        cleaned = part.strip().strip("-*• ").strip()
        if not cleaned or cleaned.casefold() in {"none", "unknown"}:
            continue
        m = _CANDIDATE_PAREN_RE.match(cleaned)
        if m:
            common = m.group(1).strip().strip("*_")
            sci = m.group(2).strip().strip("*_")
            if common:
                parsed.append((common, sci or None))
        else:
            parsed.append((cleaned.strip("*_"), None))
        if len(parsed) >= 3:
            break
    return summary or text, parsed


def _resolve_ai_candidates_in_catalog(
    raw_candidates: list[tuple[str, str | None]],
    catalog: GardenCatalog,
    language: str,
) -> list[GardenSecondOpinionCandidate]:
    """Match AI-suggested species names against the local Garden catalogue for one-click naming."""
    resolved: list[GardenSecondOpinionCandidate] = []
    seen: set[str] = set()
    for common, sci in raw_candidates:
        match = None
        for query in [q for q in (sci, common) if q and len(q.strip()) >= 2]:
            try:
                hits = catalog.owner_species(query=query.strip(), language=language)
            except Exception:
                hits = []
            if hits:
                q_cf = query.strip().casefold()
                exact = next(
                    (h for h in hits if h.scientific_name.casefold() == q_cf or h.name.casefold() == q_cf),
                    None,
                )
                match = exact or hits[0]
                break
        if match is not None:
            key = f"id:{match.species_id}"
            if key in seen:
                continue
            seen.add(key)
            resolved.append(
                GardenSecondOpinionCandidate(
                    name=match.name,
                    scientific_name=match.scientific_name,
                    species_id=match.species_id,
                    score=None,
                    rank="species",
                )
            )
        else:
            key = common.casefold()
            if key in seen:
                continue
            seen.add(key)
            resolved.append(
                GardenSecondOpinionCandidate(
                    name=common,
                    scientific_name=sci,
                    species_id=None,
                    score=None,
                    rank=None,
                )
            )
    return resolved


garden_identification_service = GardenIdentificationService()
