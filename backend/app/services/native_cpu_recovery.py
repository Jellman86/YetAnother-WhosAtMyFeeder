"""Bounded, same-artifact CPU recovery without loading native code in the parent."""

from __future__ import annotations

import asyncio
import heapq
import inspect
from itertools import count
import time
from typing import Any, Callable

from .classifier_worker_client import ClassifierWorkerClient
from .classifier_worker_protocol import build_classify_request, build_classify_video_request
from .native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError


# A request that reached the shared worker with less than this share of its
# budget already spent had a fair attempt; beyond it, a timeout is queueing.
_UNCONTENDED_QUEUE_FRACTION = 0.05
_PROGRESS_CLEANUP_SECONDS = 0.05


class NativeCpuRecoveryUnavailable(RuntimeError):
    """CPU recovery could not meet the identity or workload deadline contract."""


class _CpuRecoveryLock:
    """Give queued live work the next turn without preempting native inference."""

    def __init__(self) -> None:
        self._locked = False
        self._sequence = count()
        self._waiters: list[tuple[int, int, asyncio.Future[None]]] = []

    def locked(self) -> bool:
        return self._locked

    async def acquire(self, priority: str | None = None) -> bool:
        if not self._locked:
            self._locked = True
            return True
        # Profile refresh and shutdown take precedence over new inference;
        # background and video retain arrival order with each other.
        rank = 0 if priority is None else 1 if priority == "live" else 2
        future = asyncio.get_running_loop().create_future()
        waiter = (rank, next(self._sequence), future)
        heapq.heappush(self._waiters, waiter)
        try:
            await future
        except asyncio.CancelledError:
            if not future.cancelled():
                # Ownership was handed over before cancellation was delivered.
                self.release()
            else:
                try:
                    self._waiters.remove(waiter)
                except ValueError:
                    pass
                heapq.heapify(self._waiters)
            raise
        return True

    def release(self) -> None:
        if not self._locked:
            raise RuntimeError("CPU recovery lock is not acquired")
        while self._waiters:
            _, _, future = heapq.heappop(self._waiters)
            if not future.done():
                future.set_result(None)
                return
        self._locked = False

    async def __aenter__(self) -> None:
        await self.acquire()

    async def __aexit__(self, *_args: object) -> None:
        self.release()


class NativeCpuRecovery:
    def __init__(
        self,
        profile_getter: Callable[[], dict[str, Any]],
        quarantine: NativeCrashQuarantine,
        *,
        worker_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._profile_getter = profile_getter
        self._quarantine = quarantine
        self._worker_factory = worker_factory or self._new_worker
        self._lock = _CpuRecoveryLock()
        self._worker: Any = None
        self._profile: dict[str, Any] | None = None
        self._source_profile: dict[str, Any] | None = None
        self._states: dict[str, dict[str, Any]] = {}
        # Last completed inference time per kind of work, from send to result.
        self._warm_seconds: dict[str, float] = {}
        self._reported_states: set[tuple[str, str]] = set()
        self._generation = 0
        self._retirement_epoch = 0
        self._retired_keys: set[tuple[Any, ...]] = set()
        self._closed = False
        self._cleanup_pending = False
        self._progress_task: asyncio.Future[Any] | None = None

    def _new_worker(self) -> ClassifierWorkerClient:
        self._generation += 1
        return ClassifierWorkerClient(
            worker_name="native-cpu",
            worker_generation=self._generation,
            heartbeat_timeout_seconds=5,
            inference_provider_override=(self._profile or {}).get("provider", "cpu"),
        )

    def _cpu_profile(self, source: dict[str, Any]) -> dict[str, Any]:
        from .model_validation import host_eligible_providers

        providers = ["cpu"]
        model_id, digest = source.get("model_id"), source.get("model_sha256")
        if source.get("model_runtime") == "onnx" and model_id and digest:
            if "intel_cpu" in host_eligible_providers(model_id, artifact_sha256=digest):
                providers.insert(0, "intel_cpu")
        # Validation does not erase a later native fault. Keep the exact failed
        # profile blocked while permitting a different isolated CPU runtime.
        for provider in providers:
            profile = source | {"provider": provider}
            try:
                self._quarantine.guard(profile)
            except NativeCrashQuarantinedError:
                continue
            return profile
        raise NativeCpuRecoveryUnavailable("All same-model CPU recovery profiles are quarantined")

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {key: dict(value) for key, value in self._states.items()}

    def has_native_work(self) -> bool:
        """An idle retained worker is safe; busy, unreaped or closed recovery is not."""
        return self._closed or self._lock.locked() or self._cleanup_pending

    def _state(self, priority: str, status: str, runtime: dict[str, Any] | None = None) -> None:
        self._states[priority] = {
            "status": status,
            "reason": "native_crash_same_model_cpu",
            "at": time.time(),
            "recovered": status == "degraded",
            "runtime": runtime,
            "model_id": (self._source_profile or {}).get("model_id"),
            "configured_provider": (self._source_profile or {}).get("provider"),
        }
        if status in {"degraded", "failed"} and (priority, status) not in self._reported_states:
            self._reported_states.add((priority, status))
            from .error_diagnostics import error_diagnostics_history

            error_diagnostics_history.record(
                source="classifier",
                component="classifier_worker",
                severity="warning",
                reason_code=f"native_cpu_recovery_{status}",
                worker_pool=priority,
                message="Same-model isolated CPU recovery completed."
                if status == "degraded"
                else "Same-model isolated CPU recovery did not meet the workload contract.",
                context={
                    "status": status,
                    "worker_pool": priority,
                    "model_id": (self._profile or {}).get("model_id"),
                    "active_provider": (runtime or {}).get("active_provider"),
                },
            )

    def _clear_state(self) -> None:
        self._profile = None
        self._source_profile = None
        self._states.clear()
        self._reported_states.clear()
        self._warm_seconds.clear()

    async def refresh_profile(self) -> None:
        async with self._lock:
            if (
                self._source_profile is not None
                and await asyncio.to_thread(self._profile_getter) != self._source_profile
            ):
                await self._close_worker(suppress_if_live=True)
                self._clear_state()

    async def retire_released(self, profile: dict[str, Any]) -> bool:
        """Stop and clear CPU recovery state after the quarantined source profile is released."""
        target_key = NativeCrashQuarantine._key(profile)
        retired = False
        progress_task: asyncio.Future[Any] | None = None
        async with self._lock:
            self._retired_keys.add(target_key)
            if self._source_profile is None or NativeCrashQuarantine._key(self._source_profile) == target_key:
                self._retirement_epoch += 1
            if self._source_profile is not None and NativeCrashQuarantine._key(self._source_profile) == target_key:
                await self._close_worker(record_fault=False)
                self._clear_state()
                progress_task = self._progress_task
                retired = True
        if retired:
            await self._cancel_progress(progress_task)
        return retired

    def _validate_runtime(self, runtime: Any) -> dict[str, Any]:
        if not isinstance(runtime, dict) or runtime.get("active_provider") not in {"cpu", "intel_cpu", "tflite"}:
            raise NativeCpuRecoveryUnavailable("CPU worker did not confirm a CPU provider")
        assert self._profile is not None
        for field in ("model_id", "model_sha256", "external_weights_sha256", "labels_sha256"):
            if runtime.get(field) != self._profile.get(field):
                raise NativeCpuRecoveryUnavailable("CPU worker loaded a different artifact")
        if not runtime.get("model_sha256"):
            raise NativeCpuRecoveryUnavailable("CPU worker artifact identity is unavailable")
        return dict(runtime)

    async def _close_worker(self, *, record_fault: bool = True, suppress_if_live: bool = False) -> None:
        worker = self._worker
        if worker is None:
            return
        if not record_fault or self._closed:
            worker._suppress_fault_record = True
        if suppress_if_live:
            worker._suppress_if_signalled = True
            if not hasattr(worker, "_pre_stop_live"):
                pre_status = worker.get_status()
                worker._pre_stop_live = pre_status.get("exit_code") is None and not bool(
                    pre_status.get("transport_closed")
                )
        # Keep ownership on failed cleanup, so another request cannot replace
        # an unreaped native process. Client.kill is bounded and cancellation-safe.
        self._cleanup_pending = True
        await worker.kill()
        await worker.wait_closed()
        status = worker.get_status()
        exit_code = status.get("exit_code")
        suppressed = getattr(worker, "_suppress_fault_record", False) or self._closed
        if not suppressed and getattr(worker, "_suppress_if_signalled", False):
            if "signalled_by_owner" in status:
                suppressed = bool(status["signalled_by_owner"])
            else:
                suppressed = bool(getattr(worker, "_pre_stop_live", False))
        native_fault = not suppressed and self._quarantine.remember(self._profile, exit_code)
        self._worker = None
        self._cleanup_pending = False
        if native_fault:
            await asyncio.to_thread(self._quarantine.record, self._profile, exit_code)

    async def shutdown(self) -> None:
        self._closed = True
        async with self._lock:
            await self._close_worker(record_fault=False)
        await self._cancel_progress(self._progress_task)

    def _progress_finished(self, task: asyncio.Future[Any]) -> None:
        if not task.cancelled():
            task.exception()
        if self._progress_task is task:
            self._progress_task = None

    async def _cancel_progress(self, task: asyncio.Future[Any] | None) -> None:
        if task is not None:
            task.cancel()
            # A callback's own cancellation cleanup may block. Keep ownership
            # and stop further progress dispatch until it finishes.
            await asyncio.wait({task}, timeout=_PROGRESS_CLEANUP_SECONDS)

    async def _next_event(self) -> dict[str, Any]:
        event_task = asyncio.create_task(self._worker.next_event())
        closed_task = asyncio.create_task(self._worker.wait_closed())
        try:
            done, _ = await asyncio.wait({event_task, closed_task}, return_when=asyncio.FIRST_COMPLETED)
            if closed_task in done:
                raise NativeCpuRecoveryUnavailable("CPU worker exited")
            return event_task.result()
        finally:
            for task in (event_task, closed_task):
                task.cancel()
            await asyncio.gather(event_task, closed_task, return_exceptions=True)

    async def run(
        self,
        *,
        priority: str,
        timeout_seconds: float,
        payload: dict[str, Any],
        progress_callback: Callable[..., Any] | None = None,
    ) -> list[dict[str, Any]]:
        acquired = False
        started = False
        entered_epoch = self._retirement_epoch
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        queued_seconds = 0.0
        previous_state: dict[str, Any] | None = None
        progress_task: asyncio.Future[Any] | None = None
        work_kind = "video" if priority == "video" else "image"
        try:
            # Queueing, model load, identity checks and inference share one budget.
            # A CPU taking 45 seconds cannot be called recovered for a 35s live job.
            async with asyncio.timeout(timeout_seconds):
                await self._lock.acquire(priority)
                acquired = True
                queued_seconds = timeout_seconds - (deadline - loop.time())
                if self._closed:
                    raise NativeCpuRecoveryUnavailable("CPU recovery is shut down")
                if self._retirement_epoch != entered_epoch:
                    raise NativeCpuRecoveryUnavailable("Native profile was released after revalidation")
                if self._cleanup_pending:
                    await self._close_worker()
                profile = await asyncio.to_thread(self._profile_getter)
                if profile.get("provider") in {"cpu", "intel_cpu", "tflite"}:
                    raise NativeCpuRecoveryUnavailable("The failing profile already uses CPU")
                source_key = NativeCrashQuarantine._key(profile)
                if source_key in self._retired_keys:
                    try:
                        await asyncio.to_thread(self._quarantine.guard, profile)
                    except NativeCrashQuarantinedError:
                        # A fresh native fault re-quarantined this profile after release.
                        self._retired_keys.discard(source_key)
                    else:
                        raise NativeCpuRecoveryUnavailable("Native profile was released after revalidation")
                cpu_profile = await asyncio.to_thread(self._cpu_profile, profile)
                if cpu_profile != self._profile:
                    await self._close_worker(suppress_if_live=True)
                    self._profile = cpu_profile
                    self._source_profile = profile
                    self._states.clear()
                    self._reported_states.clear()
                    self._warm_seconds.clear()
                if self._states.get(priority, {}).get("status") == "failed":
                    raise NativeCpuRecoveryUnavailable("CPU recovery already failed for this workload")
                await asyncio.to_thread(self._quarantine.guard, cpu_profile)
                expected_seconds = self._warm_seconds.get(work_kind)
                if (
                    self._worker is not None
                    and expected_seconds is not None
                    and deadline - loop.time() < expected_seconds
                ):
                    # Starting would only end in a kill of the worker other pools share.
                    raise NativeCpuRecoveryUnavailable("Too little of this request's budget remained after queueing")
                previous_state = self._states.get(priority)
                started = True
                self._state(priority, "recovering")
                if self._worker is None:
                    self._worker = self._worker_factory()
                    await self._worker.start()
                    await self._worker.wait_until_ready(timeout_seconds=timeout_seconds)
                self._validate_runtime(self._worker.get_status().get("runtime"))
                request_id = f"cpu-{time.monotonic_ns()}"
                build = build_classify_video_request if priority == "video" else build_classify_request
                message = build(
                    worker_generation=self._worker.worker_generation,
                    request_id=request_id,
                    work_id=request_id,
                    lease_token=1,
                    **payload,
                )
                sent_at = loop.time()
                await self._worker.send(message)
                while True:
                    event = await self._next_event()
                    if event.get("type") == "exit":
                        raise NativeCpuRecoveryUnavailable("CPU worker exited")
                    if any(
                        event.get(key) != message[key]
                        for key in ("worker_generation", "request_id", "work_id", "lease_token")
                    ):
                        continue
                    if event["type"] == "error":
                        raise NativeCpuRecoveryUnavailable("CPU worker inference failed")
                    if event["type"] == "progress" and progress_callback is not None and self._progress_task is None:
                        try:
                            result = progress_callback(
                                *(
                                    event.get(key)
                                    for key in (
                                        "current_frame",
                                        "total_frames",
                                        "frame_score",
                                        "top_label",
                                        "frame_thumb",
                                        "frame_index",
                                        "clip_total",
                                        "model_name",
                                        "frame_offset_seconds",
                                    )
                                )
                            )
                            if inspect.isawaitable(result):
                                # One request-owned update keeps slow progress I/O
                                # from blocking results or accumulating per frame.
                                progress_task = asyncio.ensure_future(result)
                                self._progress_task = progress_task
                                progress_task.add_done_callback(self._progress_finished)
                        except Exception:
                            pass  # Progress is best effort, never a classification result.
                    if event["type"] == "result":
                        runtime = self._validate_runtime(event.get("runtime"))
                        self._warm_seconds[work_kind] = loop.time() - sent_at
                        self._state(priority, "degraded", runtime)
                        return event["results"]
        except BaseException as exc:
            if acquired and started:
                if isinstance(exc, asyncio.CancelledError) or (
                    isinstance(exc, TimeoutError) and queued_seconds > timeout_seconds * _UNCONTENDED_QUEUE_FRACTION
                ):
                    # Caller cancellation and budget spent queueing are not
                    # evidence that CPU cannot serve the next request. Our own
                    # uncontended deadline still disables a slow workload.
                    if previous_state is None:
                        self._states.pop(priority, None)
                    else:
                        self._states[priority] = previous_state
                else:
                    self._state(priority, "failed")
                try:
                    await self._close_worker()
                except Exception as cleanup_error:
                    if isinstance(exc, asyncio.CancelledError):
                        raise exc from cleanup_error
                    raise NativeCpuRecoveryUnavailable("CPU worker cleanup is still pending") from cleanup_error
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, Exception):
                raise
            raise NativeCpuRecoveryUnavailable("Same-model CPU recovery unavailable within workload budget") from exc
        finally:
            if acquired:
                self._lock.release()
            await self._cancel_progress(progress_task)
