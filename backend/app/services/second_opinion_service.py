"""On-demand isolated subprocess runner for second-opinion bird classification (#804).

Spawns a single dedicated classifier worker process bound to the requested model
only when an owner asks for a second opinion, keeps it warm for a short idle TTL
so checking several captures in a row stays fast, and terminates it automatically
when idle, on model config change, or on shutdown so idle RAM/VRAM cost is zero.

Never mutates ``model_manager.active_model_id`` and never touches the active
live, background, or video classifier worker pools.
"""

from __future__ import annotations

import asyncio
import base64
import io
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import structlog
from PIL import Image

from app.config import settings
from app.services.classifier_worker_client import ClassifierWorkerClient
from app.services.classifier_worker_protocol import build_classify_request
from app.services.model_manager import is_retired_model, model_manager
from app.services.second_opinion_policy import (
    canonical_model_id,
    models_are_same,
    normalize_secondary_model_id,
)

log = structlog.get_logger()

DEFAULT_SECOND_OPINION_IDLE_TTL_SECONDS = 90.0
DEFAULT_SECOND_OPINION_READY_TIMEOUT_SECONDS = 60.0
DEFAULT_SECOND_OPINION_REQUEST_TIMEOUT_SECONDS = 45.0


class SecondOpinionError(RuntimeError):
    """Base error for on-demand second-opinion classification."""


class SecondOpinionConfigError(SecondOpinionError):
    """Raised when the requested or configured second-opinion model is invalid."""


class SecondOpinionModelNotInstalledError(SecondOpinionError):
    """Raised when the requested second-opinion model is not installed on disk."""


class SecondOpinionInferenceError(SecondOpinionError):
    """Raised when the isolated worker fails to start, times out, or errors during inference."""


@dataclass(frozen=True)
class SecondOpinionRunResult:
    """Raw inference output and execution metadata from the isolated worker."""

    model_id: str
    model_name: str
    runtime: str | None
    provider: str | None
    latency_ms: int
    model_sha256: str | None
    results: list[dict[str, Any]]
    cold_start: bool = False


def _notify_stage(
    on_stage: Callable[[str, bool], None] | None,
    stage: str,
    warm: bool,
) -> None:
    if on_stage is None:
        return
    try:
        on_stage(stage, warm)
    except Exception:
        pass


def _encode_image_png_b64(image: Image.Image) -> str:
    buffer = io.BytesIO()
    rgb_image = image.convert("RGB") if image.mode != "RGB" else image
    rgb_image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class SecondOpinionService:
    """Single-flight manager for an isolated, lazily-spawned second-opinion worker."""

    def __init__(
        self,
        *,
        idle_ttl_seconds: float | None = None,
        ready_timeout_seconds: float = DEFAULT_SECOND_OPINION_READY_TIMEOUT_SECONDS,
        request_timeout_seconds: float = DEFAULT_SECOND_OPINION_REQUEST_TIMEOUT_SECONDS,
        worker_client_factory: Callable[..., Any] | None = None,
        model_manager_instance: Any | None = None,
    ) -> None:
        self._idle_ttl_seconds_override: float | None = (
            float(idle_ttl_seconds) if idle_ttl_seconds is not None else None
        )
        self._ready_timeout_seconds = max(0.05, float(ready_timeout_seconds))
        self._request_timeout_seconds = max(0.05, float(request_timeout_seconds))
        self._worker_client_factory = worker_client_factory or ClassifierWorkerClient
        self._model_manager = model_manager_instance or model_manager
        self._lock = asyncio.Lock()
        self._worker: Any | None = None
        self._warm_model_id: str | None = None
        self._generation = 0
        self._lease_counter = 0
        self._idle_task: asyncio.Task[None] | None = None
        self._last_used_monotonic: float = 0.0

    def _effective_idle_ttl_seconds(self) -> float | None:
        """Resolve the active idle-unload delay in seconds (0 = immediate, None = keep loaded)."""
        if self._idle_ttl_seconds_override is not None:
            raw: float = self._idle_ttl_seconds_override
        else:
            configured = getattr(
                settings.classification,
                "secondary_model_idle_unload_seconds",
                int(DEFAULT_SECOND_OPINION_IDLE_TTL_SECONDS),
            )
            try:
                raw = float(configured)
            except (TypeError, ValueError):
                raw = DEFAULT_SECOND_OPINION_IDLE_TTL_SECONDS
        if raw < 0:
            return None
        if raw == 0:
            return 0.0
        return raw

    def get_status(self) -> dict[str, Any]:
        worker_status = self._worker.get_status() if self._worker is not None else None
        warm = bool(
            self._worker is not None
            and worker_status is not None
            and worker_status.get("ready")
            and not worker_status.get("transport_closed")
        )
        return {
            "warm": warm,
            "model_id": self._warm_model_id if warm else None,
            "idle_ttl_seconds": self._effective_idle_ttl_seconds(),
        }

    def _resolve_and_validate_target(self, requested_model_id: str | None) -> tuple[str, str, str | None]:
        raw_target = normalize_secondary_model_id(requested_model_id) or normalize_secondary_model_id(
            getattr(settings.classification, "secondary_model_id", None)
        )
        if not raw_target:
            raise SecondOpinionConfigError(
                "No second-opinion model is configured. Choose one in Settings under Models."
            )

        target_model_id = canonical_model_id(raw_target)
        if is_retired_model(target_model_id):
            raise SecondOpinionConfigError("That model has been retired and cannot be used for second opinions.")

        meta = self._model_manager._get_registry_model_meta(target_model_id)
        if meta is None:
            raise SecondOpinionConfigError(
                f"Unknown model '{target_model_id}'. Choose an installed bird identification model in Settings."
            )
        if str(meta.get("artifact_kind") or "classifier") != "classifier":
            raise SecondOpinionConfigError("Only bird identification models can be used for second opinions.")

        # Use the canonical identifier from the static registry so downstream path lookups
        # never depend on raw user-supplied strings.
        registry_model_id = str(meta.get("id") or "").strip()
        if not registry_model_id:
            raise SecondOpinionConfigError("That model is not available for second opinions.")
        target_model_id = registry_model_id

        active_model_id = str(getattr(self._model_manager, "active_model_id", "") or "").strip()
        if models_are_same(target_model_id, active_model_id):
            raise SecondOpinionConfigError(
                "The second-opinion model matches your active identification model. "
                "Choose a different installed model in Settings."
            )

        if not self._model_manager.is_classifier_installed(target_model_id):
            raise SecondOpinionModelNotInstalledError(
                f"The model '{target_model_id}' is not installed on disk. "
                "Download it under Settings before requesting a second opinion."
            )

        spec = self._model_manager.get_model_spec(target_model_id)
        if not spec:
            raise SecondOpinionModelNotInstalledError(
                f"The model '{target_model_id}' is incomplete or missing on disk. "
                "Re-download it under Settings before requesting a second opinion."
            )

        model_name = str((meta or {}).get("name") or spec.get("name") or target_model_id)
        spec_runtime = str(spec.get("runtime") or "").strip() or None
        return target_model_id, model_name, spec_runtime

    def _is_worker_warm_locked(self, target_model_id: str) -> bool:
        if self._worker is None:
            return False
        status = self._worker.get_status()
        healthy = bool(isinstance(status, dict) and status.get("ready") and not status.get("transport_closed"))
        return healthy and models_are_same(self._warm_model_id, target_model_id)

    async def classify(
        self,
        image: Image.Image,
        *,
        model_id: str | None = None,
        camera_name: str | None = None,
        input_context: dict[str, Any] | None = None,
        on_stage: Callable[[str, bool], None] | None = None,
    ) -> SecondOpinionRunResult:
        """Run one image through the isolated second-opinion worker."""
        target_model_id, model_name, spec_runtime = self._resolve_and_validate_target(model_id)
        image_b64 = await asyncio.to_thread(_encode_image_png_b64, image)

        async with self._lock:
            self._cancel_idle_timer()
            started = time.monotonic()
            is_warm = self._is_worker_warm_locked(target_model_id)
            if not is_warm:
                _notify_stage(on_stage, "loading_model", False)
            worker = await self._ensure_worker_locked(target_model_id)
            _notify_stage(on_stage, "classifying", is_warm)

            self._lease_counter += 1
            request_id = f"second-opinion-{uuid4().hex}"
            work_id = f"second-opinion-work-{self._lease_counter}"
            lease_token = self._lease_counter

            payload = build_classify_request(
                worker_generation=self._generation,
                request_id=request_id,
                work_id=work_id,
                lease_token=lease_token,
                image_b64=image_b64,
                camera_name=camera_name,
                model_id=target_model_id,
                input_context=input_context,
            )

            try:
                await worker.send(payload)
                results, runtime = await asyncio.wait_for(
                    self._await_result_event(worker, request_id=request_id),
                    timeout=self._request_timeout_seconds,
                )
            except asyncio.CancelledError:
                log.info(
                    "Second-opinion request cancelled; terminating isolated process",
                    model_id=target_model_id,
                )
                await self._terminate_worker_locked(kill=True)
                raise
            except TimeoutError as exc:
                log.warning(
                    "Second-opinion worker timed out; terminating isolated process",
                    model_id=target_model_id,
                    timeout_seconds=self._request_timeout_seconds,
                )
                await self._terminate_worker_locked(kill=True)
                raise SecondOpinionInferenceError(
                    "The second-opinion model took too long to respond. Try again in a moment."
                ) from exc
            except SecondOpinionInferenceError:
                await self._terminate_worker_locked(kill=True)
                raise
            except Exception as exc:
                log.warning(
                    "Second-opinion worker failed during inference; resetting isolated process",
                    model_id=target_model_id,
                    error=str(exc),
                )
                await self._terminate_worker_locked(kill=True)
                raise SecondOpinionInferenceError(
                    "The second-opinion model could not finish checking this photograph. Try again in a moment."
                ) from exc

            elapsed_ms = max(1, int(round((time.monotonic() - started) * 1000.0)))
            worker_status = worker.get_status()
            effective_runtime = runtime or (worker_status.get("runtime") if isinstance(worker_status, dict) else None)
            runtime_backend = (
                str(effective_runtime.get("inference_backend") or "").strip() or spec_runtime
                if isinstance(effective_runtime, dict)
                else spec_runtime
            )
            active_provider = (
                str(effective_runtime.get("active_provider") or "").strip() or None
                if isinstance(effective_runtime, dict)
                else None
            )
            model_sha256 = (
                str(effective_runtime.get("model_sha256") or "").strip() or None
                if isinstance(effective_runtime, dict)
                else None
            )

            self._last_used_monotonic = time.monotonic()
            ttl = self._effective_idle_ttl_seconds()
            if ttl == 0.0:
                self._cancel_idle_timer()
                await self._terminate_worker_locked(kill=False)
                log.info("Unloaded second-opinion worker immediately after check", model_id=target_model_id)
            elif ttl is None:
                self._cancel_idle_timer()
            else:
                self._schedule_idle_unload(delay_seconds=ttl)

            return SecondOpinionRunResult(
                model_id=target_model_id,
                model_name=model_name,
                runtime=runtime_backend,
                provider=active_provider,
                latency_ms=elapsed_ms,
                model_sha256=model_sha256,
                results=results,
                cold_start=not is_warm,
            )

    async def _ensure_worker_locked(self, target_model_id: str) -> Any:
        if self._worker is not None:
            if self._is_worker_warm_locked(target_model_id):
                return self._worker
            await self._terminate_worker_locked(kill=False)

        self._generation += 1
        worker = self._worker_client_factory(
            worker_name=f"second-opinion:{target_model_id}",
            worker_generation=self._generation,
            heartbeat_timeout_seconds=10.0,
            model_id_override=target_model_id,
        )
        try:
            await worker.start()
            await worker.wait_until_ready(timeout_seconds=self._ready_timeout_seconds)
        except asyncio.CancelledError:
            log.info(
                "Second-opinion worker startup cancelled; terminating isolated process",
                model_id=target_model_id,
            )
            try:
                await worker.kill()
            except Exception:
                pass
            raise
        except Exception as exc:
            log.warning(
                "Second-opinion worker failed to start",
                model_id=target_model_id,
                error=str(exc),
            )
            try:
                await worker.kill()
            except Exception:
                pass
            raise SecondOpinionInferenceError(
                "The second-opinion model could not be loaded right now. Check the model files in Settings."
            ) from exc

        self._worker = worker
        self._warm_model_id = target_model_id
        log.info("Second-opinion worker ready", model_id=target_model_id, generation=self._generation)
        return worker

    async def _await_result_event(
        self,
        worker: Any,
        *,
        request_id: str,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        while True:
            event = await worker.next_event()
            if event.get("request_id") != request_id:
                continue
            event_type = event.get("type")
            if event_type == "result":
                raw_results = event.get("results")
                results = list(raw_results) if isinstance(raw_results, list) else []
                runtime = event.get("runtime") if isinstance(event.get("runtime"), dict) else None
                return results, runtime
            if event_type in {"error", "retirement"}:
                detail = str(event.get("error") or "Worker returned an error")
                raise SecondOpinionInferenceError(detail)

    def _cancel_idle_timer(self) -> None:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    def _schedule_idle_unload(self, *, delay_seconds: float) -> None:
        self._cancel_idle_timer()
        scheduled_at = self._last_used_monotonic
        sleep_seconds = max(0.0, float(delay_seconds))

        async def _unload_when_idle() -> None:
            try:
                await asyncio.sleep(sleep_seconds)
                async with self._lock:
                    if self._worker is None:
                        return
                    if self._last_used_monotonic != scheduled_at:
                        return
                    model_id = self._warm_model_id
                    await self._terminate_worker_locked(kill=False)
                    log.info("Unloaded idle second-opinion worker", model_id=model_id)
            except asyncio.CancelledError:
                return

        self._idle_task = asyncio.create_task(_unload_when_idle())

    async def apply_idle_policy(self) -> None:
        """Apply updated idle-unload policy immediately to any currently warm worker."""
        async with self._lock:
            if self._worker is None:
                self._cancel_idle_timer()
                return
            ttl = self._effective_idle_ttl_seconds()
            if ttl is None:
                self._cancel_idle_timer()
                return
            if ttl == 0.0:
                model_id = self._warm_model_id
                self._cancel_idle_timer()
                await self._terminate_worker_locked(kill=False)
                log.info("Unloaded second-opinion worker after idle policy change", model_id=model_id)
                return
            elapsed = max(0.0, time.monotonic() - self._last_used_monotonic)
            remaining = ttl - elapsed
            if remaining <= 0.0:
                model_id = self._warm_model_id
                self._cancel_idle_timer()
                await self._terminate_worker_locked(kill=False)
                log.info("Unloaded idle second-opinion worker after idle policy change", model_id=model_id)
                return
            self._schedule_idle_unload(delay_seconds=remaining)

    async def _terminate_worker_locked(self, *, kill: bool) -> None:
        worker = self._worker
        self._worker = None
        self._warm_model_id = None
        if worker is None:
            return
        try:
            if kill:
                await worker.kill()
            else:
                await worker.terminate()
        except Exception as exc:
            log.warning("Failed to stop second-opinion worker cleanly", error=str(exc))

    async def invalidate(self, model_id: str | None = None) -> None:
        """Terminate the warm worker immediately (e.g. when settings change or a model is deleted)."""
        async with self._lock:
            if self._worker is None:
                self._cancel_idle_timer()
                return
            if model_id is not None:
                # Regional variant deletions arrive as "family/region" while the warm worker tracks "family".
                base_id = str(model_id).split("/", 1)[0]
                if not models_are_same(self._warm_model_id, model_id) and not models_are_same(
                    self._warm_model_id, base_id
                ):
                    return
            self._cancel_idle_timer()
            await self._terminate_worker_locked(kill=False)

    async def shutdown(self) -> None:
        """Terminate any warm second-opinion worker on application shutdown."""
        await self.invalidate(None)


second_opinion_service = SecondOpinionService()
