import json
import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.utils.child_signals import kill_child, terminate_child
from app.utils.python_subprocess import python_subprocess_launch

from .classifier_worker_protocol import (
    WORKER_PROTOCOL_STREAM_LIMIT_BYTES,
    decode_protocol_message,
    encode_protocol_message,
)


ProcessFactory = Callable[..., Awaitable[Any]]


_STDERR_NOISE_MARKERS = (
    # Runtime banners emitted at every worker start; they carry no signal
    # beyond "the runtime initialised", so they log at debug. TensorFlow's
    # own lines are matched by their severity letter: only informational
    # and warning chatter is noise — E/F lines are faults, below.
    "absl::InitializeLog()",
    "TF-TRT Warning",
    "I tensorflow/",
    "W tensorflow/",
)
_STDERR_FAULT_MARKERS = (
    "Traceback (most recent call last):",
    "Error:",
    "Error(",
    "raise ",
    "Exception",
    "E tensorflow/",
    "F tensorflow/",
    "OP_REQUIRES failed",
)


def classify_worker_stderr_severity(text: str) -> str:
    """Errors when there are actual errors: a relayed crash traceback is a
    warning, a runtime banner is debug, everything else stays info. Faults
    are checked first so a buffer that mixes banner chatter with a crash
    still surfaces as a warning."""
    for marker in _STDERR_FAULT_MARKERS:
        if marker in text:
            return "warning"
    for marker in _STDERR_NOISE_MARKERS:
        if marker in text:
            return "debug"
    if "error" in text.lower():
        return "warning"
    return "info"


class ClassifierWorkerClient:
    def __init__(
        self,
        *,
        worker_name: str,
        worker_generation: int,
        heartbeat_timeout_seconds: float,
        process_factory: ProcessFactory | None = None,
        stderr_tail_max_bytes: int = 8192,
        terminate_timeout_seconds: float = 5.0,
        kill_timeout_seconds: float = 5.0,
        inference_provider_override: str | None = None,
        model_id_override: str | None = None,
    ) -> None:
        if inference_provider_override not in {None, "cpu", "intel_cpu"}:
            raise ValueError("Only an explicit CPU recovery override is supported")
        self._inference_provider_override = inference_provider_override
        self._model_id_override = str(model_id_override or "").strip() or None
        self.worker_name = str(worker_name)
        self.worker_generation = int(worker_generation)
        self.heartbeat_timeout_seconds = max(0.1, float(heartbeat_timeout_seconds))
        self._process_factory = process_factory or self._spawn_process
        self._stderr_tail_max_bytes = max(1, int(stderr_tail_max_bytes))
        self._terminate_timeout_seconds = max(0.01, float(terminate_timeout_seconds))
        self._kill_timeout_seconds = max(0.01, float(kill_timeout_seconds))
        self._process: Any = None
        self._ready = asyncio.Event()
        self._closed = asyncio.Event()
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._wait_task: asyncio.Task[None] | None = None
        self._stop_task: asyncio.Task[None] | None = None
        self._event_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._last_heartbeat_monotonic: float | None = None
        self._last_activity_monotonic: float | None = None
        self._last_stderr_monotonic: float | None = None
        self._busy = False
        self._current_request_id: str | None = None
        self._exit_code: int | None = None
        self._signalled_by_owner = False
        # A decoded retirement record the supervisor has not consumed yet.
        # The watchdog leaves such a worker to the consumer: replacing it
        # first would drop the assignment the record is validated against.
        self._pending_retirement = False
        self._stderr_tail = bytearray()
        self._stderr_truncated_bytes = 0
        self._runtime: dict[str, Any] | None = None

    async def start(self) -> None:
        if self._process is not None:
            return
        self._process = await self._process_factory(
            worker_name=self.worker_name,
            worker_generation=self.worker_generation,
        )
        self._reader_task = asyncio.create_task(self._reader_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())
        self._wait_task = asyncio.create_task(self._wait_loop())

    async def wait_until_ready(self, timeout_seconds: float = 5.0) -> None:
        timeout = max(0.01, float(timeout_seconds))
        ready_task = asyncio.create_task(self._ready.wait())
        closed_task = asyncio.create_task(self._closed.wait())
        try:
            done, pending = await asyncio.wait(
                {ready_task, closed_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()

            if closed_task in done and self._closed.is_set():
                raise RuntimeError(self._build_startup_failure_message())
            if ready_task in done and self._ready.is_set():
                return
            raise TimeoutError()
        except TimeoutError:
            if self._closed.is_set():
                raise RuntimeError(self._build_startup_failure_message()) from None
            raise
        finally:
            for task in (ready_task, closed_task):
                if not task.done():
                    task.cancel()

    async def send(self, message: dict[str, Any]) -> None:
        if self._process is None or getattr(self._process, "stdin", None) is None:
            raise RuntimeError("worker process is not started")
        self._process.stdin.write(encode_protocol_message(message))
        await self._process.stdin.drain()

    async def next_event(self) -> dict[str, Any]:
        message = await self._event_queue.get()
        if message.get("type") == "retirement":
            self._pending_retirement = False
        return message

    async def wait_closed(self) -> None:
        # Pipe EOF only closes the transport. Only Process.wait confirms that
        # the native worker has exited; a cancelled observer must not cancel it.
        if self._wait_task is not None:
            await asyncio.shield(self._wait_task)

    async def terminate(self) -> None:
        await self._stop(kill=False)

    async def kill(self) -> None:
        await self._stop(kill=True)

    async def _stop(self, *, kill: bool) -> None:
        if self._process is None:
            return
        if self._stop_task is None or (self._stop_task.done() and self._stop_task.exception() is not None):
            self._stop_task = asyncio.create_task(self._stop_process(kill=kill))
        elif kill and not self._stop_task.done():
            self._signal_process(kill=True)
        # Recovery/shutdown cancellation cannot orphan a native inference call.
        # Preserve cancellation, but only after the bounded cleanup completes.
        cancelled = False
        while not self._stop_task.done():
            try:
                await asyncio.shield(self._stop_task)
            except asyncio.CancelledError:
                cancelled = True
        self._stop_task.result()
        if cancelled:
            raise asyncio.CancelledError

    def _signal_process(self, *, kill: bool) -> bool:
        try:
            if kill:
                signalled = kill_child(self._process)
            else:
                signalled = terminate_child(self._process)
        except ProcessLookupError:
            # The process may exit between checking returncode and signalling.
            return False
        if signalled:
            self._signalled_by_owner = True
        return signalled

    async def _stop_process(self, *, kill: bool) -> None:
        self._signal_process(kill=kill)
        if not kill:
            try:
                await asyncio.wait_for(self.wait_closed(), self._terminate_timeout_seconds)
                return
            except TimeoutError:
                self._signal_process(kill=True)
        await asyncio.wait_for(self.wait_closed(), self._kill_timeout_seconds)

    def get_status(self) -> dict[str, Any]:
        return {
            "worker_name": self.worker_name,
            "worker_generation": self.worker_generation,
            "ready": self._ready.is_set() and not self._closed.is_set() and self._stop_task is None,
            "transport_closed": self._closed.is_set(),
            "busy": self._busy,
            "current_request_id": self._current_request_id,
            "last_heartbeat_monotonic": self._last_heartbeat_monotonic,
            "last_activity_monotonic": self._last_activity_monotonic,
            "last_stderr_monotonic": self._last_stderr_monotonic,
            "heartbeat_timeout_seconds": self.heartbeat_timeout_seconds,
            "exit_code": self._exit_code,
            "signalled_by_owner": self._signalled_by_owner,
            "pending_retirement": self._pending_retirement,
            "recent_stderr_excerpt": self._stderr_excerpt(),
            "stderr_truncated_bytes": self._stderr_truncated_bytes,
            "runtime": dict(self._runtime) if self._runtime else None,
        }

    async def _reader_loop(self) -> None:
        try:
            while True:
                raw = await self._process.stdout.readline()
                if not raw:
                    return
                try:
                    message = decode_protocol_message(raw)
                except ValueError:
                    self._append_stdout_noise(raw)
                    continue
                if message.get("worker_generation") not in {None, self.worker_generation}:
                    continue
                self._last_activity_monotonic = time.monotonic()
                message_type = message["type"]
                if message_type == "ready":
                    runtime = message.get("runtime")
                    if isinstance(runtime, dict) and runtime:
                        self._runtime = dict(runtime)
                    self._ready.set()
                elif message_type == "heartbeat":
                    self._last_heartbeat_monotonic = time.monotonic()
                    self._busy = bool(message.get("busy"))
                    self._current_request_id = message.get("request_id")
                else:
                    if message_type == "retirement":
                        self._pending_retirement = True
                    await self._event_queue.put(message)
        finally:
            self._mark_closed()

    async def _stderr_loop(self) -> None:
        while True:
            raw = await self._process.stderr.read(4096)
            if not raw:
                return
            self._append_stderr(raw)

    async def _wait_loop(self) -> None:
        try:
            returncode = await self._process.wait()
            # Only publish the exit once the reader has drained the pipe:
            # the watchdog keys replacement off exit_code, and a retirement
            # record flushed just before exit must be queued (and flagged
            # pending) before the exit can be acted on.
            await asyncio.gather(self._reader_task, self._stderr_task, return_exceptions=True)
            self._exit_code = returncode
            self._busy = False
            self._current_request_id = None
        finally:
            self._mark_closed()

    def _append_stderr(self, data: bytes) -> None:
        if not data:
            return
        self._last_stderr_monotonic = time.monotonic()
        self._stderr_tail.extend(data)

        # Forward worker stderr to main process log so it's visible in docker logs
        try:
            text = data.decode("utf-8", errors="replace").strip()
            if text:
                from structlog import get_logger

                log = get_logger()
                severity = classify_worker_stderr_severity(text)
                getattr(log, severity)(f"Worker {self.worker_name} stderr", text=text)
        except Exception:
            pass

        overflow = len(self._stderr_tail) - self._stderr_tail_max_bytes
        if overflow > 0:
            del self._stderr_tail[:overflow]
            self._stderr_truncated_bytes += overflow

    def _append_stdout_noise(self, data: bytes) -> None:
        if not data:
            return
        stripped = data.rstrip(b"\r\n")
        if not stripped:
            return
        self._append_stderr(b"[stdout-noise] " + stripped + b"\n")

    def _stderr_excerpt(self) -> str:
        if not self._stderr_tail:
            return ""
        return bytes(self._stderr_tail).decode("utf-8", errors="replace")

    def _build_startup_failure_message(self) -> str:
        message = f"classifier worker exited before ready worker={self.worker_name} generation={self.worker_generation}"
        if self._exit_code is not None:
            message += f" exit_code={self._exit_code}"
        stderr_excerpt = self._stderr_excerpt().strip()
        if stderr_excerpt:
            message += f" stderr={stderr_excerpt}"
        return message

    def _mark_closed(self) -> None:
        if self._closed.is_set():
            return
        try:
            self._closed.set()
        except RuntimeError:
            pass

    async def _spawn_process(self, *, worker_name: str, worker_generation: int) -> Any:
        backend_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        environment = None
        if self._inference_provider_override is not None:
            environment = {
                **os.environ,
                "CLASSIFICATION__INFERENCE_PROVIDER": self._inference_provider_override,
                "YA_WAMF_NATIVE_CPU_RECOVERY": "1",
            }
        approval = getattr(self, "_native_worker_approval", None)
        if approval is not None or "YA_WAMF_NATIVE_APPROVAL" in os.environ:
            environment = dict(os.environ if environment is None else environment)
            environment.pop("YA_WAMF_NATIVE_APPROVAL", None)
            if approval is not None:
                environment["YA_WAMF_NATIVE_APPROVAL"] = json.dumps(approval)
        if self._model_id_override is not None or "YA_WAMF_WORKER_MODEL_ID" in os.environ:
            environment = dict(os.environ if environment is None else environment)
            environment.pop("YA_WAMF_WORKER_MODEL_ID", None)
            if self._model_id_override is not None:
                environment["YA_WAMF_WORKER_MODEL_ID"] = self._model_id_override
        executable, environment = python_subprocess_launch(environment)
        # The stream limit is the protocol's own: both ends read newline-framed
        # JSON, and a single high-quality frame is megabytes of base64.
        return await asyncio.create_subprocess_exec(
            executable,
            "-m",
            "app.services.classifier_worker_process",
            worker_name,
            str(worker_generation),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=backend_root,
            limit=WORKER_PROTOCOL_STREAM_LIMIT_BYTES,
            env=environment,
        )
