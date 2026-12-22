import asyncio
import inspect
import itertools
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

import structlog

from .classifier_worker_client import ClassifierWorkerClient
from .classifier_worker_protocol import (
    GPU_RUNTIME_FAILURE_CODES,
    build_classify_request,
    build_classify_video_request,
)
from .native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError

log = structlog.get_logger()


def _sanitize_retirement_detail(raw: object) -> str:
    """Bound worker-reported detail before it reaches metrics or health.

    The worker is our own child, but its error text originates in native
    runtimes; keep it printable, single-line, and short so it can never
    become trusted markup or unbounded log content."""
    text = "".join(ch for ch in str(raw or "") if ch.isprintable())
    return " ".join(text.split())[:280]


WorkPriority = Literal["live", "background", "video"]


class ClassifierWorkerHeartbeatTimeoutError(RuntimeError):
    pass


class ClassifierWorkerDeadlineExceededError(RuntimeError):
    pass


class ClassifierWorkerExitedError(RuntimeError):
    pass


class ClassifierWorkerStartupTimeoutError(RuntimeError):
    pass


class ClassifierWorkerCircuitOpenError(RuntimeError):
    pass


@dataclass
class _WorkerSlot:
    priority: WorkPriority
    index: int
    worker_name: str
    worker_generation: int
    worker: Any | None
    consumer_task: asyncio.Task[None] | None


@dataclass
class _Assignment:
    priority: WorkPriority
    worker_name: str
    worker_generation: int
    request_id: str
    work_id: str
    lease_token: int
    started_at: float
    future: asyncio.Future[list[dict[str, Any]]]
    progress_callback: Callable[..., Awaitable[None] | None] | None = None


class ClassifierSupervisor:
    def __init__(
        self,
        *,
        live_worker_count: int,
        background_worker_count: int,
        video_worker_count: int = 1,
        heartbeat_timeout_seconds: float,
        hard_deadline_seconds: float,
        video_heartbeat_timeout_seconds: float | None = None,
        background_hard_deadline_seconds: float | None = None,
        video_hard_deadline_seconds: float | None = None,
        worker_ready_timeout_seconds: float = 20.0,
        video_worker_ready_timeout_seconds: float | None = None,
        warmup_liveness_timeout_seconds: float | None = None,
        worker_factory=None,
        watchdog_interval_seconds: float = 0.05,
        restart_window_seconds: float = 60.0,
        restart_threshold: int = 3,
        breaker_cooldown_seconds: float = 60.0,
        crash_quarantine: NativeCrashQuarantine | None = None,
    ) -> None:
        self._crash_quarantine = crash_quarantine
        self._worker_counts = {
            "live": max(1, int(live_worker_count)),
            "background": max(1, int(background_worker_count)),
            "video": max(1, int(video_worker_count)),
        }
        base_heartbeat_timeout_seconds = max(0.01, float(heartbeat_timeout_seconds))
        # A video analysis is one long native job, so its worker is judged on a
        # longer silence than an image worker; the hard deadline stays the backstop.
        self._heartbeat_timeout_seconds: dict[WorkPriority, float] = {
            "live": base_heartbeat_timeout_seconds,
            "background": base_heartbeat_timeout_seconds,
            "video": max(
                0.01,
                float(video_heartbeat_timeout_seconds)
                if video_heartbeat_timeout_seconds is not None
                else base_heartbeat_timeout_seconds,
            ),
        }
        base_hard_deadline_seconds = max(0.01, float(hard_deadline_seconds))
        self._hard_deadline_seconds = {
            "live": base_hard_deadline_seconds,
            "background": max(
                0.01,
                float(background_hard_deadline_seconds)
                if background_hard_deadline_seconds is not None
                else base_hard_deadline_seconds,
            ),
            "video": max(
                0.01,
                float(video_hard_deadline_seconds)
                if video_hard_deadline_seconds is not None
                else base_hard_deadline_seconds,
            ),
        }
        base_ready_timeout_seconds = max(0.01, float(worker_ready_timeout_seconds))
        self._worker_ready_timeout_seconds = {
            "live": base_ready_timeout_seconds,
            "background": base_ready_timeout_seconds,
            "video": max(
                0.01,
                float(video_worker_ready_timeout_seconds)
                if video_worker_ready_timeout_seconds is not None
                else base_ready_timeout_seconds,
            ),
        }
        # A cold model load legitimately starves heartbeats for minutes
        # (native imports and GPU kernel compiles hold the GIL), so until a
        # worker has completed its first request it is judged against this
        # longer window instead of the steady-state heartbeat timeout.
        self._warmup_liveness_timeout_seconds = (
            max(max(self._heartbeat_timeout_seconds.values()), float(warmup_liveness_timeout_seconds))
            if warmup_liveness_timeout_seconds is not None
            else None
        )
        self._completed_once: set[tuple[str, int]] = set()
        self._watchdog_interval_seconds = max(0.01, float(watchdog_interval_seconds))
        self._restart_window_seconds = max(0.01, float(restart_window_seconds))
        self._restart_threshold = max(1, int(restart_threshold))
        self._breaker_cooldown_seconds = max(0.01, float(breaker_cooldown_seconds))
        self._worker_factory = worker_factory
        self._slots: dict[WorkPriority, list[_WorkerSlot]] = {"live": [], "background": [], "video": []}
        self._assignments: dict[str, _Assignment] = {}
        # Workers whose replacement is under way. The dead worker keeps its slot
        # until the new one is ready, so without this the slot looks idle to a
        # queued request and dead to the watchdog, and both act on it again.
        self._replacing: set[str] = set()
        self._cleanup_pending: dict[str, Any] = {}
        # Set exactly while no failed worker is awaiting reap. CPU recovery
        # waits on this barrier so it cannot load a native model alongside
        # a failed GPU child that has not been reaped yet.
        self._cleanup_idle = asyncio.Event()
        self._cleanup_idle.set()
        self._cleanup_barrier_timeout_seconds = 30.0
        self._metrics = {
            "live": {
                "workers": 0,
                "restarts": 0,
                "last_exit_reason": None,
                "last_stderr_excerpt": "",
                "last_stderr_truncated_bytes": 0,
                "last_runtime_recovery": None,
                "runtime": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "background": {
                "workers": 0,
                "restarts": 0,
                "last_exit_reason": None,
                "last_stderr_excerpt": "",
                "last_stderr_truncated_bytes": 0,
                "last_runtime_recovery": None,
                "runtime": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "video": {
                "workers": 0,
                "restarts": 0,
                "last_exit_reason": None,
                "last_stderr_excerpt": "",
                "last_stderr_truncated_bytes": 0,
                "last_runtime_recovery": None,
                "runtime": None,
                "circuit_open": False,
                "circuit_open_until_monotonic": None,
            },
            "late_results_ignored": 0,
        }
        for _priority in ("live", "background", "video"):
            self._metrics[_priority]["last_retirement"] = None
        self._restart_history: dict[WorkPriority, deque[float]] = {
            "live": deque(),
            "background": deque(),
            "video": deque(),
        }
        self._consumer_tasks: set[asyncio.Task[None]] = set()
        self._progress_tasks: set[asyncio.Task[Any]] = set()
        self._request_counter = itertools.count(1)
        self._condition = asyncio.Condition()
        self._start_locks: dict[WorkPriority, asyncio.Lock] = {
            "live": asyncio.Lock(),
            "background": asyncio.Lock(),
            "video": asyncio.Lock(),
        }
        self._pool_started: dict[WorkPriority, bool] = {"live": False, "background": False, "video": False}
        # Starting or restoring a pool outlives the request that asked for it (see _run_pool_task).
        self._pool_tasks: dict[WorkPriority, asyncio.Task[None] | None] = {
            "live": None,
            "background": None,
            "video": None,
        }
        self._watchdog_task: asyncio.Task[None] | None = None
        self._started = False
        self._shutting_down = False
        self._pending_requests: dict[tuple[WorkPriority, str, int], asyncio.Future[None]] = {}

        # Global lock to ensure only one worker across all pools can be
        # initializing at a time. This prevents RAM/GPU spikes when loading
        # large "Elite" models.
        self._global_init_lock = asyncio.Lock()

    async def start(self, priority: WorkPriority | None = None) -> None:
        if self._shutting_down:
            raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
        priorities: tuple[WorkPriority, ...]
        if priority is None:
            priorities = ("live", "background", "video")
        else:
            priorities = (priority,)

        if self._watchdog_task is None:
            self._watchdog_task = asyncio.create_task(self._watchdog_loop())

        previously_started = {current: self._pool_started[current] for current in priorities}
        await asyncio.gather(*(self._ensure_pool_started(current) for current in priorities))
        await asyncio.gather(
            *(self._restore_unavailable_slots(current) for current in priorities if previously_started[current])
        )
        self._started = any(self._pool_started.values())

    async def shutdown(self) -> None:
        self._shutting_down = True
        pool_tasks = [task for task in self._pool_tasks.values() if task is not None and not task.done()]
        for task in pool_tasks:
            task.cancel()
        if pool_tasks:
            await asyncio.gather(*pool_tasks, return_exceptions=True)
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            await asyncio.gather(self._watchdog_task, return_exceptions=True)
        consumer_tasks = list(self._consumer_tasks)
        for task in consumer_tasks:
            task.cancel()
        if consumer_tasks:
            await asyncio.gather(*consumer_tasks, return_exceptions=True)
        self._consumer_tasks.clear()
        workers = dict(self._cleanup_pending)
        for slots in self._slots.values():
            for slot in slots:
                if slot.worker is not None:
                    workers[slot.worker_name] = slot.worker
        cleanup_results = await asyncio.gather(
            *(self._close_failed_worker(worker, record_crash=False) for worker in workers.values()),
            return_exceptions=True,
        )
        for task in list(self._progress_tasks):
            task.cancel()
        if self._progress_tasks:
            await asyncio.gather(*self._progress_tasks, return_exceptions=True)
        self._progress_tasks.clear()
        for result in cleanup_results:
            if isinstance(result, BaseException):
                raise result

    async def restart_pool(self, priority: WorkPriority | None = None) -> None:
        """
        Restart all workers in the pool.
        Useful for picking up model changes or other configuration updates.
        """
        if self._shutting_down:
            return
        priorities: tuple[WorkPriority, ...]
        if priority is None:
            priorities = ("live", "background", "video")
        else:
            priorities = (priority,)

        for p in priorities:
            if self._shutting_down:
                return
            async with self._start_locks[p]:
                if self._shutting_down:
                    return
                for index, slot in enumerate(list(self._slots[p])):
                    if self._shutting_down:
                        return
                    if slot.worker is not None:
                        # Replacing the worker will terminate the old one and spawn a new one.
                        # This picks up new model configuration from active_model.json.
                        # Only record crash evidence if the worker had already died before we
                        # signalled it; teardown aborts on intentional stop are not runtime faults.
                        await self._replace_worker(
                            p,
                            index,
                            reason="pool_restart",
                            assignment_error=ClassifierWorkerExitedError(
                                "Worker restarted due to configuration change"
                            ),
                            kill=True,
                            suppress_if_live=True,
                        )
                if self._active_worker_count(p) == 0:
                    self._metrics[p]["runtime"] = None
                    if self._metrics[p]["last_exit_reason"] == "native_runtime_quarantined":
                        if self._crash_quarantine is None:
                            self._metrics[p]["last_exit_reason"] = None
                        else:
                            try:
                                await asyncio.to_thread(self._crash_quarantine.guard)
                            except NativeCrashQuarantinedError:
                                pass
                            else:
                                self._metrics[p]["last_exit_reason"] = None

    def get_metrics(self) -> dict[str, Any]:
        return {
            "live": dict(self._metrics["live"]),
            "background": dict(self._metrics["background"]),
            "video": dict(self._metrics["video"]),
            "late_results_ignored": self._metrics["late_results_ignored"],
        }

    def has_native_work(self) -> bool:
        """Include native cleanup after an admission lease has been reclaimed."""
        return bool(self._assignments or self._cleanup_pending or self._replacing)

    def live_worker_wait_budget(self) -> float:
        return self._ready_timeout_seconds("live") + self._cleanup_barrier_timeout_seconds

    def _ready_live_workers(self) -> list[_WorkerSlot]:
        return [
            slot for slot in self._slots["live"] if slot.worker is not None and slot.worker_name not in self._replacing
        ]

    def live_worker_recovery_budget(self) -> float:
        preparing = not self._pool_started["live"] or any(
            slot.worker is None or slot.worker_name in self._replacing for slot in self._slots["live"]
        )
        return self.live_worker_wait_budget() if preparing and not self._ready_live_workers() else 0.0

    def live_recovery_queue_grace(self, lease_seconds: float) -> float:
        ready = self._ready_live_workers()
        if not ready:
            return self.live_worker_recovery_budget()

        # A silent worker can still be within its first-request grace period.
        # Let the current lease and one replacement resolve before dropping its queue.
        now = time.monotonic()
        remaining_lease = 0.0
        for slot in ready:
            assignment = self._assignments.get(slot.worker_name)
            if assignment is None:
                return 0.0
            active_at = self._last_assignment_activity(assignment, slot.worker.get_status())
            if now - active_at < self._heartbeat_timeout_seconds["live"]:
                return 0.0
            remaining_lease = max(remaining_lease, lease_seconds - (now - assignment.started_at))
        return remaining_lease + self.live_worker_wait_budget()

    async def classify(
        self,
        *,
        priority: WorkPriority,
        work_id: str,
        lease_token: int,
        image_rgb: bytes,
        width: int,
        height: int,
        camera_name: str | None,
        model_id: str | None,
        input_context: dict[str, Any] | None = None,
        model_kind: str = "bird",
        on_assigned: Callable[[], None] | None = None,
    ) -> list[dict[str, Any]]:
        return await self._submit_request(
            priority=priority,
            work_id=str(work_id),
            lease_token=int(lease_token),
            on_assigned=on_assigned,
            build_message=lambda slot, request_id: build_classify_request(
                worker_generation=slot.worker_generation,
                request_id=request_id,
                work_id=str(work_id),
                lease_token=int(lease_token),
                image_rgb=image_rgb,
                width=width,
                height=height,
                camera_name=camera_name,
                model_id=model_id,
                input_context=input_context,
                model_kind=model_kind,
            ),
        )

    async def classify_video(
        self,
        *,
        work_id: str,
        lease_token: int,
        video_path: str,
        stride: int = 5,
        max_frames: int | None = None,
        progress_callback: Callable[..., Awaitable[None] | None] | None = None,
        input_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        return await self._submit_request(
            priority="video",
            work_id=str(work_id),
            lease_token=int(lease_token),
            build_message=lambda slot, request_id: build_classify_video_request(
                worker_generation=slot.worker_generation,
                request_id=request_id,
                work_id=str(work_id),
                lease_token=int(lease_token),
                video_path=video_path,
                stride=int(stride),
                max_frames=max_frames,
                input_context=input_context,
            ),
            progress_callback=progress_callback,
        )

    async def _submit_request(
        self,
        *,
        priority: WorkPriority,
        work_id: str,
        lease_token: int,
        build_message: Callable[[_WorkerSlot, str], dict[str, Any]],
        progress_callback: Callable[..., Awaitable[None] | None] | None = None,
        on_assigned: Callable[[], None] | None = None,
    ) -> list[dict[str, Any]]:
        if self._shutting_down:
            raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
        await self._guard_native_crash_quarantine(priority)
        await self.start(priority)
        self._refresh_circuit_state(priority)
        await self._restore_unavailable_slots(priority)
        if self._metrics[priority]["circuit_open"]:
            raise ClassifierWorkerCircuitOpenError(f"{priority} classifier circuit is open")

        if self._active_worker_count(priority) == 0:
            raise ClassifierWorkerExitedError(f"No active workers available for {priority}")

        loop = asyncio.get_running_loop()
        request_id = f"req-{next(self._request_counter)}"
        future: asyncio.Future[list[dict[str, Any]]] = loop.create_future()
        future.add_done_callback(self._consume_future_exception)

        request_key = (priority, work_id, lease_token)
        pending_future = loop.create_future()

        async with self._condition:
            self._pending_requests[request_key] = pending_future
            try:
                slot = await self._wait_for_idle_slot(priority, request_key)
            finally:
                self._pending_requests.pop(request_key, None)

            assignment = _Assignment(
                priority=priority,
                worker_name=slot.worker_name,
                worker_generation=slot.worker_generation,
                request_id=request_id,
                work_id=work_id,
                lease_token=lease_token,
                started_at=time.monotonic(),
                future=future,
                progress_callback=progress_callback,
            )
            self._assignments[slot.worker_name] = assignment
            if on_assigned is not None:
                on_assigned()

        try:
            await slot.worker.send(build_message(slot, request_id))
        except Exception as exc:
            assignment_error = ClassifierWorkerExitedError(f"worker send failed: {type(exc).__name__}")
            current_slot = self._find_slot(slot.worker_name)
            if current_slot is not None and current_slot.worker_generation == slot.worker_generation:
                await self._replace_worker(
                    priority,
                    current_slot.index,
                    reason="send_failed",
                    assignment_error=assignment_error,
                    kill=False,
                )
            else:
                assignment = self._assignments.pop(slot.worker_name, None)
                if assignment is not None and not assignment.future.done():
                    assignment.future.set_exception(assignment_error)
                async with self._condition:
                    self._condition.notify_all()
            raise assignment_error from exc
        return await future

    async def abort_request(
        self,
        *,
        priority: WorkPriority,
        work_id: str,
        lease_token: int,
        reason: str = "coordinator_lease_expired",
    ) -> bool:
        request_key = (priority, work_id, lease_token)

        match: _Assignment | None = None
        slot: _WorkerSlot | None = None

        async with self._condition:
            if request_key in self._pending_requests:
                pending_future = self._pending_requests[request_key]
                if not pending_future.done():
                    pending_future.set_exception(
                        ClassifierWorkerDeadlineExceededError(
                            f"worker aborted before assignment work_id={work_id} lease_token={lease_token}"
                        )
                    )
                self._condition.notify_all()
                return True

            for assignment in self._assignments.values():
                if (
                    assignment.priority == priority
                    and assignment.work_id == work_id
                    and assignment.lease_token == lease_token
                ):
                    match = assignment
                    slot = self._find_slot(assignment.worker_name)
                    break

        if match is None or slot is None or slot.worker is None:
            return False

        await self._replace_worker(
            priority,
            slot.index,
            reason=reason,
            assignment_error=ClassifierWorkerDeadlineExceededError(
                f"worker aborted after lease expiry work_id={work_id} lease_token={lease_token}"
            ),
            kill=True,
        )
        return True

    async def _ensure_pool_started(self, priority: WorkPriority) -> None:
        if self._pool_started[priority]:
            return
        await self._run_pool_task(priority, self._start_pool)

    async def _run_pool_task(self, priority: WorkPriority, work: Callable[[WorkPriority], Awaitable[None]]) -> None:
        """Run pool start-up or slot restore as the supervisor's own task, and wait on it shielded.

        A worker loads its model before it reports ready, and a cold accelerator compile of a large
        model (ConvNeXt Large on an Intel NPU: about 16 s) can outlast the lease of the request that
        triggered it. Cancelling that request used to terminate the half-loaded worker, so the compile
        never reached the cache and every later request began the same cold load and expired too.
        Now the request gives up alone; the worker finishes loading and serves the next one.
        """
        task = self._pool_tasks[priority]
        if task is None or task.done():
            task = asyncio.create_task(work(priority))
            # Read the outcome even when every waiting request was cancelled.
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            self._pool_tasks[priority] = task
        await asyncio.shield(task)

    async def _start_pool(self, priority: WorkPriority) -> None:
        async with self._start_locks[priority]:
            if self._pool_started[priority]:
                return

            slots: list[_WorkerSlot] = []
            for index in range(self._worker_counts[priority]):
                try:
                    slots.append(await self._spawn_worker(priority, index, generation=1))
                except BaseException as exc:
                    if not slots:
                        self._slots[priority] = []
                        self._metrics[priority]["workers"] = 0
                        raise exc
                    slots.append(
                        _WorkerSlot(
                            priority=priority,
                            index=index,
                            worker_name=f"{priority}-{index}",
                            worker_generation=1,
                            worker=None,
                            consumer_task=None,
                        )
                    )
                    if isinstance(exc, ClassifierWorkerStartupTimeoutError):
                        self._metrics[priority]["last_exit_reason"] = "startup_timeout"
                    elif isinstance(exc, NativeCrashQuarantinedError):
                        self._metrics[priority]["last_exit_reason"] = "native_runtime_quarantined"
                    else:
                        self._metrics[priority]["last_exit_reason"] = "startup_failed"

            self._slots[priority] = slots
            self._metrics[priority]["workers"] = len(slots)
            self._pool_started[priority] = True
            self._metrics[priority]["workers"] = self._active_worker_count(priority)

    async def _wait_for_idle_slot(
        self, priority: WorkPriority, request_key: tuple[WorkPriority, str, int]
    ) -> _WorkerSlot:
        while True:
            await self._guard_native_crash_quarantine(priority)
            if request_key in self._pending_requests and self._pending_requests[request_key].done():
                raise self._pending_requests[request_key].exception() or ClassifierWorkerDeadlineExceededError(
                    "worker aborted before assignment"
                )

            for slot in self._slots[priority]:
                if slot.worker_name in self._replacing:
                    continue
                if slot.worker is not None and slot.worker_name not in self._assignments:
                    await self._guard_native_crash_quarantine(
                        priority, getattr(slot.worker, "_native_launch_profile", None)
                    )
                    if slot.worker_name in self._replacing or self._slots[priority][slot.index] is not slot:
                        continue
                    return slot
            # A slot under replacement is worth waiting for; a pool with no worker
            # left and nothing on the way is not, and the caller queues again.
            if not any(
                slot.worker is not None or slot.worker_name in self._replacing for slot in self._slots[priority]
            ):
                raise ClassifierWorkerExitedError(f"No active workers available for {priority}")
            await self._condition.wait()

    async def _restore_unavailable_slots(self, priority: WorkPriority) -> None:
        if not self._pool_started[priority]:
            return
        if all(slot.worker is not None for slot in self._slots[priority]):
            return
        await self._run_pool_task(priority, self._restore_slots)

    async def _restore_slots(self, priority: WorkPriority) -> None:
        async with self._start_locks[priority]:
            for index, slot in enumerate(list(self._slots[priority])):
                if slot.worker is not None:
                    continue
                try:
                    self._slots[priority][index] = await self._spawn_worker(
                        priority,
                        index,
                        generation=slot.worker_generation,
                    )
                except NativeCrashQuarantinedError:
                    self._record_unavailable_slot(priority, index, "native_runtime_quarantined")
                    raise
                except ClassifierWorkerStartupTimeoutError:
                    self._record_unavailable_slot(priority, index, "startup_timeout")
                    continue
                except Exception:
                    self._record_unavailable_slot(priority, index, "startup_failed")
                    continue
            self._metrics[priority]["workers"] = self._active_worker_count(priority)

    async def _spawn_worker(self, priority: WorkPriority, index: int, generation: int) -> _WorkerSlot:
        if self._shutting_down:
            raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
        profile = await self._guard_native_crash_quarantine(priority)
        if self._shutting_down:
            raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
        worker_name = f"{priority}-{index}"
        if worker_name in self._cleanup_pending:
            try:
                await self._close_failed_worker(self._cleanup_pending[worker_name])
            except Exception as exc:
                raise ClassifierWorkerExitedError(f"Previous worker cleanup is pending: {worker_name}") from exc
        worker = None
        ready_timeout_seconds = self._ready_timeout_seconds(priority)
        try:
            if self._worker_factory is None:
                worker = ClassifierWorkerClient(
                    worker_name=worker_name,
                    worker_generation=generation,
                    heartbeat_timeout_seconds=self._heartbeat_timeout_seconds[priority],
                )
            else:
                worker = await self._worker_factory(
                    worker_name=worker_name,
                    worker_generation=generation,
                    priority=priority,
                    index=index,
                )

            # Serialize model loading across all pools to prevent RAM/GPU spikes
            worker._native_launch_profile = profile
            async with self._global_init_lock:
                if self._shutting_down:
                    raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
                await self._guard_native_crash_quarantine(priority, profile)
                approval = getattr(self._crash_quarantine, "worker_approval", None)
                worker._native_worker_approval = (
                    await asyncio.to_thread(approval, profile) if callable(approval) else None
                )
                if self._shutting_down:
                    raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
                await worker.start()
                await worker.wait_until_ready(timeout_seconds=ready_timeout_seconds)
            if self._shutting_down:
                raise ClassifierWorkerExitedError("Classifier supervisor is shutting down")
            self._record_worker_runtime(priority, worker)
            if self._metrics[priority]["last_exit_reason"] == "native_runtime_quarantined":
                self._metrics[priority]["last_exit_reason"] = None
        except asyncio.CancelledError:
            await self._close_failed_worker(worker, suppress_if_live=True)
            raise
        except TimeoutError as exc:
            await self._close_failed_worker(worker, suppress_if_live=True)
            if self._shutting_down:
                raise ClassifierWorkerExitedError("Classifier supervisor is shutting down") from exc
            await self._guard_native_crash_quarantine(priority)
            self._record_start_failure(priority, worker, reason="startup_timeout")
            raise ClassifierWorkerStartupTimeoutError(
                f"worker startup timed out worker={worker_name} generation={generation} timeout={ready_timeout_seconds}"
            ) from exc
        except Exception as exc:
            await self._close_failed_worker(worker, record_crash=not self._shutting_down)
            if self._shutting_down:
                raise ClassifierWorkerExitedError("Classifier supervisor is shutting down") from exc
            await self._guard_native_crash_quarantine(priority)
            self._record_start_failure(priority, worker, reason="startup_failed")
            raise ClassifierWorkerExitedError(str(exc) or "worker failed during startup") from exc
        consumer_task = asyncio.create_task(self._consume_worker_events(worker_name, generation, worker))
        self._consumer_tasks.add(consumer_task)
        consumer_task.add_done_callback(self._consumer_tasks.discard)
        return _WorkerSlot(
            priority=priority,
            index=index,
            worker_name=worker_name,
            worker_generation=generation,
            worker=worker,
            consumer_task=consumer_task,
        )

    async def wait_for_cleanup(self, timeout_seconds: float | None = None) -> None:
        """Wait until every failed worker has been reaped.

        Raises ``TimeoutError`` rather than releasing the caller early: a
        caller that times out must fail closed, not load another native
        model beside an unreaped child."""
        if not self._cleanup_pending:
            return
        timeout = self._cleanup_barrier_timeout_seconds if timeout_seconds is None else float(timeout_seconds)
        await asyncio.wait_for(self._cleanup_idle.wait(), timeout)

    async def _close_failed_worker(
        self,
        worker: Any,
        *,
        kill: bool = False,
        record_crash: bool = True,
        suppress_if_live: bool = False,
    ) -> None:
        if worker is None:
            return
        if not record_crash or self._shutting_down:
            worker._suppress_crash_record = True
        if suppress_if_live:
            worker._suppress_if_signalled = True
            if not hasattr(worker, "_pre_stop_live"):
                pre_status = worker.get_status()
                worker._pre_stop_live = pre_status.get("exit_code") is None and not bool(
                    pre_status.get("transport_closed")
                )
        # Retain ownership until reaping is confirmed. Even a cleanup timeout
        # must not let a retry load another native model alongside this worker.
        self._cleanup_pending[worker.worker_name] = worker
        self._cleanup_idle.clear()
        if kill:
            await worker.kill()
        else:
            await worker.terminate()
        await worker.wait_closed()
        self._cleanup_pending.pop(worker.worker_name, None)
        if not self._cleanup_pending:
            self._cleanup_idle.set()
        if getattr(worker, "_suppress_crash_record", False) or self._shutting_down:
            return
        status = worker.get_status()
        if getattr(worker, "_suppress_if_signalled", False):
            if "signalled_by_owner" in status:
                if status["signalled_by_owner"]:
                    return
            elif getattr(worker, "_pre_stop_live", False):
                return
        exit_code = status.get("exit_code")
        if self._crash_quarantine is not None and self._crash_quarantine.remember(
            getattr(worker, "_native_launch_profile", None), exit_code
        ):
            await asyncio.to_thread(
                self._crash_quarantine.record,
                getattr(worker, "_native_launch_profile", None),
                exit_code,
            )

    async def _guard_native_crash_quarantine(
        self, priority: WorkPriority, profile: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        if self._crash_quarantine is None:
            return None
        try:
            return await asyncio.to_thread(self._crash_quarantine.guard, profile)
        except NativeCrashQuarantinedError:
            self._metrics[priority]["last_exit_reason"] = "native_runtime_quarantined"
            raise

    def _ready_timeout_seconds(self, priority: WorkPriority) -> float:
        """How long a worker may take to say it is ready.

        A worker builds its classifier before it reports ready, so this is the
        model-load budget. The warm-up window exists precisely because a cold
        load (native imports, NPU and GPU kernel compiles) can take minutes on
        slow hardware; a shorter handshake budget killed every such worker at
        the twenty-second mark and the pool never started.
        """
        timeout = self._worker_ready_timeout_seconds[priority]
        if self._warmup_liveness_timeout_seconds is not None:
            timeout = max(timeout, self._warmup_liveness_timeout_seconds)
        return timeout

    def _record_worker_runtime(self, priority: WorkPriority, worker: Any) -> None:
        status = worker.get_status() if worker is not None and hasattr(worker, "get_status") else {}
        runtime = status.get("runtime") if isinstance(status, dict) else None
        if isinstance(runtime, dict) and runtime:
            self._metrics[priority]["runtime"] = dict(runtime)

    def _record_start_failure(self, priority: WorkPriority, worker: Any, *, reason: str) -> None:
        status = worker.get_status() if worker is not None and hasattr(worker, "get_status") else {}
        self._metrics[priority]["last_exit_reason"] = reason
        self._metrics[priority]["last_stderr_excerpt"] = str(status.get("recent_stderr_excerpt") or "")
        self._metrics[priority]["last_stderr_truncated_bytes"] = int(status.get("stderr_truncated_bytes") or 0)

    def _record_unavailable_slot(self, priority: WorkPriority, index: int, reason: str) -> None:
        slot = self._slots[priority][index]
        self._slots[priority][index] = _WorkerSlot(
            priority=priority,
            index=index,
            worker_name=slot.worker_name,
            worker_generation=slot.worker_generation,
            worker=None,
            consumer_task=slot.consumer_task,
        )
        self._metrics[priority]["last_exit_reason"] = reason
        self._metrics[priority]["workers"] = self._active_worker_count(priority)
        self._record_restart(priority)

    def _active_worker_count(self, priority: WorkPriority) -> int:
        return sum(1 for slot in self._slots[priority] if slot.worker is not None)

    async def _consume_worker_events(self, worker_name: str, generation: int, worker: Any) -> None:
        while True:
            if self._shutting_down:
                return
            try:
                message = await worker.next_event()
            except asyncio.CancelledError:
                raise
            if self._shutting_down:
                return
            current_slot = self._find_slot(worker_name)
            if current_slot is None or current_slot.worker_generation != generation:
                self._metrics["late_results_ignored"] += 1
                continue

            assignment = self._assignments.get(worker_name)
            if message["type"] == "runtime_recovery":
                self._metrics[current_slot.priority]["last_runtime_recovery"] = dict(message.get("recovery") or {})
                continue
            if message["type"] == "retirement":
                await self._handle_worker_retirement(current_slot, generation, worker, assignment, message)
                continue
            if message["type"] == "progress":
                if assignment is None:
                    self._metrics["late_results_ignored"] += 1
                    continue
                if (
                    assignment.worker_generation != generation
                    or message.get("request_id") != assignment.request_id
                    or message.get("work_id") != assignment.work_id
                    or int(message.get("lease_token") or -1) != assignment.lease_token
                ):
                    self._metrics["late_results_ignored"] += 1
                    continue
                if assignment.progress_callback is not None:
                    callback_result = assignment.progress_callback(
                        message.get("current_frame"),
                        message.get("total_frames"),
                        message.get("frame_score"),
                        message.get("top_label"),
                        message.get("frame_thumb"),
                        message.get("frame_index"),
                        message.get("clip_total"),
                        message.get("model_name"),
                        message.get("frame_offset_seconds"),
                    )
                    if inspect.isawaitable(callback_result):
                        progress_task = asyncio.create_task(callback_result)
                        self._progress_tasks.add(progress_task)
                        progress_task.add_done_callback(self._progress_tasks.discard)
                        progress_task.add_done_callback(self._consume_progress_exception)
                continue
            if assignment is None:
                self._metrics["late_results_ignored"] += 1
                continue

            if (
                assignment.worker_generation != generation
                or message.get("request_id") != assignment.request_id
                or message.get("work_id") != assignment.work_id
                or int(message.get("lease_token") or -1) != assignment.lease_token
            ):
                self._metrics["late_results_ignored"] += 1
                continue

            self._assignments.pop(worker_name, None)
            if message["type"] == "result":
                if isinstance(message.get("runtime"), dict) and message["runtime"]:
                    self._metrics[current_slot.priority]["runtime"] = dict(message["runtime"])
                    evidence = message["runtime"].get("crop_execution")
                    if isinstance(evidence, dict):
                        from app.services.inference_execution import latest_model_execution

                        previous = self._metrics[current_slot.priority].get("crop_execution")
                        latest = latest_model_execution(evidence.get("model_id"), [previous, evidence])
                        if latest is not None:
                            self._metrics[current_slot.priority]["crop_execution"] = latest.model_dump(mode="json")
                self._completed_once.add((worker_name, generation))
                if not assignment.future.done():
                    assignment.future.set_result(list(message["results"]))
            else:
                if not assignment.future.done():
                    assignment.future.set_exception(RuntimeError(str(message.get("error") or "worker_error")))
            async with self._condition:
                self._condition.notify_all()

    async def _handle_worker_retirement(
        self,
        slot: _WorkerSlot,
        generation: int,
        worker: Any,
        assignment: _Assignment | None,
        message: dict[str, Any],
    ) -> None:
        if self._shutting_down:
            return
        # A retirement only counts for the exact in-flight request that
        # provoked it. Anything stale is ignored like a late result, so a
        # dying worker cannot quarantine a profile on someone else's lease.
        if (
            assignment is None
            or assignment.worker_generation != generation
            or message.get("request_id") != assignment.request_id
            or message.get("work_id") != assignment.work_id
            or int(message.get("lease_token") or -1) != assignment.lease_token
        ):
            self._metrics["late_results_ignored"] += 1
            return

        # Claim the slot before the first await, so the watchdog cannot
        # replace this worker (dropping the assignment and the retirement
        # with it) while the record is being persisted.
        if slot.worker_name in self._replacing:
            return
        self._replacing.add(slot.worker_name)
        # Register cleanup ownership before the quarantine below becomes
        # visible: from this moment wait_for_cleanup() blocks, so no other
        # request can observe the quarantine and slip into CPU recovery
        # while evidence is persisted and the child is still unreaped.
        # _close_failed_worker re-registers the same entry when it reaps.
        if slot.worker_name not in self._cleanup_pending:
            self._cleanup_pending[slot.worker_name] = worker
            self._cleanup_idle.clear()
        raw_code = str(message.get("error_code") or "")
        error_code = raw_code if raw_code in GPU_RUNTIME_FAILURE_CODES else "unknown_gpu_runtime_failure"
        detail = _sanitize_retirement_detail(message.get("error"))
        priority = slot.priority
        self._metrics[priority]["last_retirement"] = {
            "error_code": error_code,
            "detail": detail,
            "worker_name": slot.worker_name,
            "worker_generation": generation,
            "at": time.time(),
        }
        # Block the profile in memory first (synchronous, cannot be
        # cancelled), so the replacement path below can never respawn the
        # same GPU profile; persistence follows off the event loop.
        profile = getattr(worker, "_native_launch_profile", None)
        try:
            if self._crash_quarantine is not None and self._crash_quarantine.remember_retirement(profile):
                await asyncio.to_thread(self._crash_quarantine.record_retirement, profile, error_code, detail)
        except BaseException:
            # Release only the replacement claim. Cleanup ownership stays
            # registered until reap actually succeeds: dropping it here
            # (for example when shutdown cancels this consumer) would let
            # wait_for_cleanup() report an unreaped child as cleaned up.
            # The watchdog or shutdown close path reaps it from the same
            # registry entry.
            self._replacing.discard(slot.worker_name)
            raise

        retirement_error = NativeCrashQuarantinedError(
            f"Classifier GPU worker retired after {error_code}: {detail}"
            if detail
            else f"Classifier GPU worker retired after {error_code}"
        )
        log.error(
            "Classifier worker retired after GPU runtime failure",
            worker=slot.worker_name,
            pool=priority,
            generation=generation,
            error_code=error_code,
            detail=detail,
        )
        # Reap before the caller is released: _replace_worker closes (waits
        # for) the old child and only then fails the assignment, so CPU
        # recovery cannot start a second native model alongside the failed
        # worker. The quarantine guard inside stops a new GPU worker with
        # the same launch profile instead of looping through PIDs.
        await self._replace_worker(
            priority,
            slot.index,
            reason="gpu_worker_retired",
            assignment_error=retirement_error,
            kill=False,
            already_claimed=True,
        )

    @staticmethod
    def _last_assignment_activity(assignment: _Assignment, status: dict[str, Any]) -> float:
        last_activity = status.get("last_activity_monotonic")
        if not isinstance(last_activity, (int, float)):
            last_activity = status.get("last_heartbeat_monotonic")
        # A worker printing to stderr is alive even if imports starve the heartbeat.
        last_stderr = status.get("last_stderr_monotonic")
        candidates = [assignment.started_at]
        candidates.extend(float(value) for value in (last_activity, last_stderr) if isinstance(value, (int, float)))
        return max(candidates)

    async def _watchdog_loop(self) -> None:
        while not self._shutting_down:
            await asyncio.sleep(self._watchdog_interval_seconds)
            if self._shutting_down:
                return
            for priority in ("live", "background", "video"):
                # If a startup or restart operation is in progress, skip watchdog
                # checks for this priority to prevent race conditions that could
                # leak worker processes.
                if self._start_locks[priority].locked():
                    continue

                for index, slot in enumerate(list(self._slots[priority])):
                    if slot.worker is None or slot.worker_name in self._replacing:
                        continue
                    status = slot.worker.get_status()
                    if status.get("pending_retirement"):
                        # A retirement record is queued for the consumer,
                        # which validates it against the live assignment and
                        # drives replacement itself. Replacing from here
                        # first would drop that assignment and discard the
                        # record before it can quarantine anything.
                        continue
                    exit_code = status.get("exit_code")
                    if exit_code is not None:
                        await self._replace_worker(
                            priority,
                            index,
                            reason=f"exit_code_{exit_code}",
                            assignment_error=ClassifierWorkerExitedError(f"worker exited with code {exit_code}"),
                            kill=False,
                        )
                        continue

                    if status.get("transport_closed"):
                        await self._replace_worker(
                            priority,
                            index,
                            reason="transport_closed",
                            assignment_error=ClassifierWorkerExitedError("worker protocol stream closed"),
                            kill=True,
                        )
                        continue

                    assignment = self._assignments.get(slot.worker_name)
                    if assignment is None:
                        continue
                    now = time.monotonic()
                    liveness_reference = self._last_assignment_activity(assignment, status)
                    warming_up = (
                        self._warmup_liveness_timeout_seconds is not None
                        and (slot.worker_name, slot.worker_generation) not in self._completed_once
                    )
                    liveness_budget = (
                        self._warmup_liveness_timeout_seconds
                        if warming_up
                        else self._heartbeat_timeout_seconds[priority]
                    )
                    if now - liveness_reference > liveness_budget:
                        await self._replace_worker(
                            priority,
                            index,
                            reason="heartbeat_timeout",
                            assignment_error=ClassifierWorkerHeartbeatTimeoutError("worker heartbeat timed out"),
                            kill=True,
                        )
                        continue
                    deadline_budget = self._hard_deadline_seconds[priority]
                    if warming_up:
                        deadline_budget = max(deadline_budget, self._warmup_liveness_timeout_seconds)
                    if now - assignment.started_at > deadline_budget:
                        await self._replace_worker(
                            priority,
                            index,
                            reason="hard_deadline",
                            assignment_error=ClassifierWorkerDeadlineExceededError("worker hard deadline exceeded"),
                            kill=True,
                        )

    async def _replace_worker(
        self,
        priority: WorkPriority,
        index: int,
        *,
        reason: str,
        assignment_error: Exception,
        kill: bool,
        already_claimed: bool = False,
        record_crash: bool = True,
        suppress_if_live: bool = False,
    ) -> None:
        slot = self._slots[priority][index]
        if slot.worker_name in self._replacing and not already_claimed:
            return
        self._replacing.add(slot.worker_name)
        try:
            worker_status = slot.worker.get_status()
            assignment = self._assignments.pop(slot.worker_name, None)
            self._log_replacement(slot, worker_status, assignment, reason=reason, killed=kill)
            try:
                await self._close_failed_worker(
                    slot.worker,
                    kill=kill,
                    record_crash=record_crash,
                    suppress_if_live=suppress_if_live,
                )
            except Exception as exc:
                self._record_unavailable_slot(priority, index, "cleanup_failed")
                if assignment is not None and not assignment.future.done():
                    assignment.future.set_exception(ClassifierWorkerExitedError("worker cleanup failed"))
                log.error("Classifier worker cleanup failed", worker=slot.worker_name, error=str(exc))
                return
            if assignment is not None and not assignment.future.done():
                try:
                    await self._guard_native_crash_quarantine(priority)
                except NativeCrashQuarantinedError as exc:
                    # Keep a more specific quarantine error (for example a
                    # retirement carrying the original OpenCL code) over
                    # the guard's generic message.
                    if not isinstance(assignment_error, NativeCrashQuarantinedError):
                        assignment_error = exc
                assignment.future.set_exception(assignment_error)
            if self._shutting_down:
                return
            self._completed_once.discard((slot.worker_name, slot.worker_generation))
            self._metrics[priority]["restarts"] += 1
            self._metrics[priority]["last_exit_reason"] = reason
            self._metrics[priority]["last_stderr_excerpt"] = str(worker_status.get("recent_stderr_excerpt") or "")
            self._metrics[priority]["last_stderr_truncated_bytes"] = int(
                worker_status.get("stderr_truncated_bytes") or 0
            )
            self._record_restart(priority)
            try:
                new_slot = await self._spawn_worker(priority, index, generation=slot.worker_generation + 1)
            except NativeCrashQuarantinedError:
                self._record_unavailable_slot(priority, index, "native_runtime_quarantined")
            except ClassifierWorkerStartupTimeoutError:
                self._record_unavailable_slot(priority, index, "startup_timeout")
                log.error("Classifier worker replacement timed out", worker=slot.worker_name, pool=priority)
            except Exception as exc:
                self._record_unavailable_slot(priority, index, "startup_failed")
                log.error(
                    "Classifier worker replacement failed to start",
                    worker=slot.worker_name,
                    pool=priority,
                    error=str(exc),
                )
            else:
                # DEFENSIVE: If another concurrent _replace_worker (e.g. from restart_pool)
                # replaced this slot while we were awaiting _spawn_worker, we must kill
                # the worker we just spawned to prevent a zombie process leak.
                if self._slots[priority][index] is not slot:
                    await new_slot.worker.kill()
                    return

                self._slots[priority][index] = new_slot
                self._metrics[priority]["workers"] = self._active_worker_count(priority)
                log.info(
                    "Classifier worker replaced",
                    worker=slot.worker_name,
                    pool=priority,
                    generation=new_slot.worker_generation,
                    reason=reason,
                )
        except asyncio.CancelledError:
            if assignment is not None and not assignment.future.done():
                assignment.future.set_exception(assignment_error)
            if self._slots[priority][index] is slot:
                self._record_unavailable_slot(priority, index, "replacement_cancelled")
            raise
        finally:
            self._replacing.discard(slot.worker_name)
            async with self._condition:
                self._condition.notify_all()

    def _log_replacement(
        self,
        slot: _WorkerSlot,
        worker_status: dict[str, Any],
        assignment: _Assignment | None,
        *,
        reason: str,
        killed: bool,
    ) -> None:
        """One line per kill with the numbers the decision rested on, so a false
        positive can be told from a hung worker after the fact."""
        now = time.monotonic()

        def age(key: str) -> float | None:
            value = worker_status.get(key)
            return round(now - float(value), 2) if isinstance(value, (int, float)) else None

        excerpt = str(worker_status.get("recent_stderr_excerpt") or "").strip()
        log.warning(
            "Replacing classifier worker",
            worker=slot.worker_name,
            pool=slot.priority,
            generation=slot.worker_generation,
            reason=reason,
            killed=killed,
            busy=bool(worker_status.get("busy")),
            request_id=assignment.request_id if assignment is not None else None,
            work_id=assignment.work_id if assignment is not None else None,
            seconds_in_request=round(now - assignment.started_at, 2) if assignment is not None else None,
            seconds_since_heartbeat=age("last_heartbeat_monotonic"),
            seconds_since_activity=age("last_activity_monotonic"),
            seconds_since_stderr=age("last_stderr_monotonic"),
            liveness_budget_seconds=self._heartbeat_timeout_seconds[slot.priority],
            restarts_in_window=len(self._restart_history[slot.priority]) + 1,
            restart_threshold=self._restart_threshold,
            stderr_excerpt=excerpt[-300:] if excerpt else None,
        )

    def _find_slot(self, worker_name: str) -> _WorkerSlot | None:
        for priority in ("live", "background", "video"):
            for slot in self._slots[priority]:
                if slot.worker_name == worker_name:
                    return slot
        return None

    def _record_restart(self, priority: WorkPriority) -> None:
        now = time.monotonic()
        history = self._restart_history[priority]
        history.append(now)
        while history and now - history[0] > self._restart_window_seconds:
            history.popleft()
        if len(history) >= self._restart_threshold:
            self._metrics[priority]["circuit_open"] = True
            self._metrics[priority]["circuit_open_until_monotonic"] = now + self._breaker_cooldown_seconds
            log.warning(
                "Classifier worker circuit opened",
                pool=priority,
                restarts_in_window=len(history),
                window_seconds=self._restart_window_seconds,
                cooldown_seconds=self._breaker_cooldown_seconds,
            )

    def _refresh_circuit_state(self, priority: WorkPriority) -> None:
        if not self._metrics[priority]["circuit_open"]:
            return
        open_until = self._metrics[priority]["circuit_open_until_monotonic"]
        if isinstance(open_until, (int, float)) and time.monotonic() >= float(open_until):
            self._metrics[priority]["circuit_open"] = False
            self._metrics[priority]["circuit_open_until_monotonic"] = None
            history = self._restart_history[priority]
            history.clear()

    @staticmethod
    def _consume_future_exception(future: asyncio.Future[list[dict[str, Any]]]) -> None:
        if future.cancelled():
            return
        try:
            future.exception()
        except Exception:
            pass

    @staticmethod
    def _consume_progress_exception(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        try:
            task.exception()
        except Exception:
            pass
