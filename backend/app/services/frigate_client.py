"""Centralized Frigate HTTP client service.

Provides a single source of truth for all Frigate API interactions,
with connection pooling, authentication, and consistent error handling.
"""

import math
import asyncio
from pathlib import Path
import re
import time

import aiofiles
import httpx
import structlog
from collections.abc import Awaitable
from datetime import datetime, timezone
from typing import Optional
from app.config import settings
from app.models.garden_motion import MOTION_RECORDING_BYTE_LIMIT
from app.models.service_connections import FrigateFailureKind
from app.services.frigate_readiness import (
    FRIGATE_NOT_READY,
    NOT_READY_CONNECTION,
    NOT_READY_SERVER_ERROR,
    NOT_READY_TIMEOUT,
    FrigateReadinessGate,
)
from app.services.service_connections import frigate_reachability
from app.utils.diagnostic_redaction import safe_connection_error

log = structlog.get_logger()

READINESS_CHECK_TIMEOUT_SECONDS = 5.0


class FrigateEventsFetchError(RuntimeError):
    """Frigate did not return a confirmed, usable event-history response."""


class MotionRecordingTooLarge(ValueError):
    """The recording is larger than a motion scan may download; retrying the same window cannot help."""


class FrigateClient:
    """HTTP client for Frigate API interactions.

    Features:
    - Connection pooling for efficiency
    - Centralized auth header management
    - Consistent timeout and error handling
    """

    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None
        self.readiness = FrigateReadinessGate(self._answers_readiness_check)

    def _get_client(self) -> httpx.AsyncClient:
        """Get or create the shared HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=30.0)
        return self._client

    def _get_headers(self) -> dict:
        """Build headers for Frigate requests, including auth token if configured."""
        headers = {}
        if settings.frigate.frigate_auth_token:
            headers["Authorization"] = f"Bearer {settings.frigate.frigate_auth_token}"
        return headers

    @property
    def base_url(self) -> str:
        """Get the configured Frigate base URL."""
        return settings.frigate.frigate_url

    async def get(self, path: str, params: Optional[dict] = None, timeout: float = 30.0) -> httpx.Response:
        """Make a GET request to Frigate API.

        Args:
            path: API path (e.g., '/api/events' or 'api/version')
            params: Optional query parameters
            timeout: Request timeout in seconds

        Returns:
            httpx.Response object
        """
        url = f"{self.base_url}/{path.lstrip('/')}"
        client = self._get_client()
        return await self._recorded(client.get(url, params=params, headers=self._get_headers(), timeout=timeout))

    async def post(self, path: str, json: Optional[dict] = None, timeout: float = 30.0) -> httpx.Response:
        """Make a POST request to Frigate API.

        Args:
            path: API path
            json: Optional JSON body
            timeout: Request timeout in seconds

        Returns:
            httpx.Response object
        """
        url = f"{self.base_url}/{path.lstrip('/')}"
        client = self._get_client()
        return await self._recorded(client.post(url, json=json, headers=self._get_headers(), timeout=timeout))

    async def _recorded(self, request: Awaitable[httpx.Response]) -> httpx.Response:
        """Note whether Frigate answered, so Health reports what the last request saw."""
        asked = self.base_url
        started = time.monotonic()
        try:
            response = await request
        except httpx.TimeoutException:
            self._record_failure(asked, started, "timeout")
            raise
        except httpx.RequestError:
            self._record_failure(asked, started, "connection")
            raise
        self._record_response(asked, started, response.status_code)
        return response

    def _is_current_reading(self, asked: str, started: float) -> bool:
        # The address can change while a request waits; the old address says nothing about the new one.
        if asked != self.base_url:
            return False
        frigate_reachability.measuring(asked)
        return frigate_reachability.supersedes(started)

    def _record_response(self, asked: str, started: float, status_code: int) -> None:
        if self._is_current_reading(asked, started):
            frigate_reachability.record_response(status_code, datetime.now(timezone.utc))

    def _record_failure(self, asked: str, started: float, kind: FrigateFailureKind) -> None:
        if self._is_current_reading(asked, started):
            frigate_reachability.record_failure(kind, datetime.now(timezone.utc))

    async def _answers_readiness_check(self) -> bool:
        """Whether Frigate's API is up. A refused token is still an answer: that is a
        configuration fault for Health to report, not Frigate starting."""
        try:
            response = await self.get("api/version", timeout=READINESS_CHECK_TIMEOUT_SECONDS)
        except httpx.HTTPError:
            return False
        return response.status_code < 500

    async def get_version(self) -> Optional[str]:
        """Get Frigate version string."""
        try:
            resp = await self.get("api/version", timeout=10.0)
            if resp.status_code == 200:
                return resp.text.strip().strip('"')
        except Exception as e:
            log.error("Failed to get Frigate version", error=safe_connection_error(e))
        return None

    async def get_snapshot(self, event_id: str, crop: bool = True, quality: int = 95) -> Optional[bytes]:
        """Fetch snapshot image for an event.

        Args:
            event_id: Frigate event ID
            crop: Whether to crop to detection region
            quality: JPEG quality (1-100)

        Returns:
            Image bytes or None if failed
        """
        snapshot, _error = await self.get_snapshot_with_error(event_id, crop=crop, quality=quality)
        return snapshot

    async def get_snapshot_with_error(
        self,
        event_id: str,
        crop: bool = True,
        quality: int = 95,
        timeout: float = 30.0,
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Fetch snapshot image for an event with explicit error reason."""
        params = {"crop": 1 if crop else 0, "quality": quality}
        try:
            resp = await self.get(f"api/events/{event_id}/snapshot.jpg", params=params, timeout=timeout)
            if resp.status_code == 200:
                return resp.content, None
            if resp.status_code == 404:
                # Frigate announces objects it later discards; the caller decides what a missing one means.
                log.debug("Snapshot not found", event_id=event_id)
                return None, "snapshot_not_found"
            log.warning("Failed to fetch snapshot", event_id=event_id, status=resp.status_code)
            return None, f"snapshot_http_{resp.status_code}"
        except httpx.TimeoutException:
            log.warning("Snapshot fetch timed out", event_id=event_id)
            return None, "snapshot_timeout"
        except httpx.RequestError as e:
            log.error("Error fetching snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "snapshot_request_error"
        except Exception as e:
            log.error("Error fetching snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "snapshot_unknown_error"

    async def get_snapshot_bounded(
        self,
        event_id: str,
        *,
        crop: bool = True,
        quality: int = 95,
        timeout: float = 30.0,
        max_bytes: int = 16 * 1024 * 1024,
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Stream a Frigate snapshot with a hard byte ceiling so oversized bodies are never buffered."""
        asked = self.base_url
        started = time.monotonic()
        url = f"{asked}/api/events/{event_id}/snapshot.jpg"
        params = {"crop": 1 if crop else 0, "quality": quality}
        headers = {**self._get_headers(), "Accept-Encoding": "identity"}
        client = self._get_client()
        try:
            async with client.stream("GET", url, params=params, headers=headers, timeout=timeout) as resp:
                self._record_response(asked, started, resp.status_code)
                if resp.status_code == 404:
                    log.debug("Snapshot not found", event_id=event_id)
                    return None, "snapshot_not_found"
                if resp.status_code != 200:
                    log.warning("Failed to fetch snapshot", event_id=event_id, status=resp.status_code)
                    return None, f"snapshot_http_{resp.status_code}"
                content_encoding = resp.headers.get("content-encoding", "identity").strip().lower()
                if content_encoding not in {"", "identity"}:
                    log.warning(
                        "Upstream snapshot used compressed encoding",
                        event_id=event_id,
                        content_encoding=content_encoding,
                    )
                    return None, "snapshot_compressed_encoding"
                content_length = resp.headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > max_bytes:
                            log.warning(
                                "Upstream snapshot Content-Length exceeded limit",
                                event_id=event_id,
                                content_length=int(content_length),
                                max_bytes=max_bytes,
                            )
                            return None, "snapshot_too_large"
                    except ValueError:
                        pass
                buf = bytearray()
                async for chunk in resp.aiter_raw():
                    if len(buf) + len(chunk) > max_bytes:
                        log.warning(
                            "Upstream snapshot stream exceeded byte limit",
                            event_id=event_id,
                            max_bytes=max_bytes,
                        )
                        return None, "snapshot_too_large"
                    buf.extend(chunk)
                return bytes(buf), None
        except httpx.TimeoutException:
            self._record_failure(asked, started, "timeout")
            log.warning("Snapshot fetch timed out", event_id=event_id)
            return None, "snapshot_timeout"
        except httpx.RequestError as e:
            self._record_failure(asked, started, "connection")
            log.error("Error fetching snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "snapshot_request_error"
        except Exception as e:
            log.error("Error fetching snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "snapshot_unknown_error"

    async def get_clean_snapshot_with_error(
        self,
        event_id: str,
        timeout: float = 30.0,
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Fetch Frigate's unannotated, uncropped, full-resolution best frame."""
        try:
            resp = await self.get(f"api/events/{event_id}/snapshot-clean.webp", timeout=timeout)
            if resp.status_code == 200:
                return resp.content, None
            if resp.status_code == 404:
                log.debug("Clean snapshot not found", event_id=event_id)
                return None, "clean_snapshot_not_found"
            log.warning("Failed to fetch clean snapshot", event_id=event_id, status=resp.status_code)
            return None, f"clean_snapshot_http_{resp.status_code}"
        except httpx.TimeoutException:
            log.warning("Clean snapshot fetch timed out", event_id=event_id)
            return None, "clean_snapshot_timeout"
        except httpx.RequestError as e:
            log.error("Error fetching clean snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "clean_snapshot_request_error"
        except Exception as e:
            log.error("Error fetching clean snapshot", event_id=event_id, error=safe_connection_error(e))
            return None, "clean_snapshot_unknown_error"

    async def get_clip_with_error(self, event_id: str, timeout: float = 20.0) -> tuple[Optional[bytes], Optional[str]]:
        """Fetch video clip for an event with explicit error reason."""
        try:
            resp = await self.get(f"api/events/{event_id}/clip.mp4", timeout=timeout)
            if resp.status_code == 200:
                return resp.content, None
            if resp.status_code == 404:
                # Expected state: Frigate simply never stored a clip for this
                # event. The caller reports the absence honestly to the UI.
                log.info("Clip not found", event_id=event_id)
                return None, "clip_not_found"
            if resp.status_code == 400:
                try:
                    payload = resp.json()
                except Exception:
                    payload = None
                message = str((payload or {}).get("message") or "")
                if "No recordings found for the specified time range" in message:
                    log.info("Clip recordings not retained", event_id=event_id)
                    return None, "clip_not_retained"
            log.warning("Failed to fetch clip", event_id=event_id, status=resp.status_code)
            return None, f"clip_http_{resp.status_code}"
        except httpx.TimeoutException:
            log.warning("Clip fetch timed out", event_id=event_id)
            return None, "clip_timeout"
        except httpx.RequestError as e:
            log.error("Error fetching clip", event_id=event_id, error=safe_connection_error(e))
            return None, "clip_request_error"
        except Exception as e:
            log.error("Unexpected error fetching clip", event_id=event_id, error=safe_connection_error(e))
            return None, "clip_unknown_error"

    async def download_clip_to_file(
        self, event_id: str, dest_path: str, timeout: float = 20.0
    ) -> tuple[bool, Optional[str]]:
        """Stream the event clip straight to a file.

        Mirrors get_clip_with_error's status mapping, but the clip never passes
        through this process's heap - whole clips transiting memory were the
        dominant transient behind glibc arena retention in the API process
        (#341).
        """
        url = f"{self.base_url}/api/events/{event_id}/clip.mp4"
        client = self._get_client()
        try:
            async with client.stream("GET", url, headers=self._get_headers(), timeout=timeout) as resp:
                if resp.status_code == 200:
                    async with aiofiles.open(dest_path, "wb") as f:
                        async for chunk in resp.aiter_bytes(256 * 1024):
                            await f.write(chunk)
                    return True, None
                if resp.status_code == 404:
                    # Expected state: Frigate never stored a clip for this event.
                    log.info("Clip not found", event_id=event_id)
                    return False, "clip_not_found"
                if resp.status_code == 400:
                    try:
                        payload = (await resp.aread()).decode("utf-8", errors="replace")
                    except Exception:
                        payload = ""
                    if "No recordings found for the specified time range" in payload:
                        log.info("Clip recordings not retained", event_id=event_id)
                        return False, "clip_not_retained"
                log.warning("Failed to fetch clip", event_id=event_id, status=resp.status_code)
                return False, f"clip_http_{resp.status_code}"
        except httpx.TimeoutException:
            log.warning("Clip fetch timed out", event_id=event_id)
            return False, "clip_timeout"
        except httpx.RequestError as e:
            log.error("Error fetching clip", event_id=event_id, error=safe_connection_error(e))
            return False, "clip_request_error"
        except Exception as e:
            log.error("Unexpected error fetching clip", event_id=event_id, error=safe_connection_error(e))
            return False, "clip_unknown_error"

    async def get_clip(self, event_id: str) -> Optional[bytes]:
        """Fetch video clip for an event."""
        clip, _ = await self.get_clip_with_error(event_id)
        return clip

    async def get_recording_clip_with_error(
        self, camera: str, after: int, before: int, timeout: float = 20.0
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Fetch a clip from Frigate's continuous recording for a camera/time window.

        Unlike the per-event clip, this reads the continuous recording, which usually
        still covers a briefly-tracked object even when the event snapshot/clip is gone.
        """
        try:
            resp = await self.get(f"api/{camera}/start/{after}/end/{before}/clip.mp4", timeout=timeout)
            if resp.status_code == 200:
                return resp.content, None
            if resp.status_code == 404:
                log.warning("Recording clip not found", camera=camera, after=after, before=before)
                return None, "clip_not_found"
            if resp.status_code == 400:
                try:
                    payload = resp.json()
                except Exception:
                    payload = None
                message = str((payload or {}).get("message") or "")
                if "No recordings found for the specified time range" in message:
                    log.warning("Recording not retained for window", camera=camera, after=after, before=before)
                    return None, "clip_not_retained"
            log.warning("Failed to fetch recording clip", camera=camera, status=resp.status_code)
            return None, f"clip_http_{resp.status_code}"
        except httpx.TimeoutException:
            log.warning("Recording clip fetch timed out", camera=camera, after=after, before=before)
            return None, "clip_timeout"
        except httpx.RequestError as e:
            log.error("Error fetching recording clip", camera=camera, error=safe_connection_error(e))
            return None, "clip_request_error"
        except Exception as e:
            log.error("Unexpected error fetching recording clip", camera=camera, error=safe_connection_error(e))
            return None, "clip_unknown_error"

    async def download_motion_recording(
        self, camera: str, start: float, end: float, destination: Path, *, byte_limit: int = MOTION_RECORDING_BYTE_LIMIT
    ) -> None:
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", camera)
            or not all(math.isfinite(v) for v in (start, end))
            or not 0 < start < end <= start + 10
        ):
            raise ValueError("Invalid bounded motion recording window")
        url = f"{self.base_url}/api/{camera}/start/{start:.6f}/end/{end:.6f}/clip.mp4"
        headers = {**self._get_headers(), "Accept-Encoding": "identity"}
        async with asyncio.timeout(20), self._get_client().stream("GET", url, headers=headers, timeout=10) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Motion recordings must not use compressed HTTP encoding")
            size = 0
            async with aiofiles.open(destination, "wb") as output:
                async for chunk in response.aiter_bytes(256 * 1024):
                    size += len(chunk)
                    if size > byte_limit:
                        raise MotionRecordingTooLarge("Motion recording exceeds its byte limit")
                    await output.write(chunk)
            if size == 0:
                raise ValueError("Motion recording is empty")

    async def get_alignment_snapshot_with_error(
        self, event_id: str, timeout: float = 5.0
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Read an uncropped native detection frame, including older PNG clean copies."""
        from urllib.parse import quote

        if not isinstance(event_id, str) or not event_id.strip() or event_id in {".", ".."}:
            return None, "alignment_snapshot_invalid_input"
        try:
            for extension in ("webp", "png"):
                response = await self.get(
                    f"api/events/{quote(event_id, safe='')}/snapshot-clean.{extension}", timeout=timeout
                )
                if response.status_code == 404 and extension == "webp":
                    continue
                if response.status_code == 200 and response.headers.get("content-type", "").startswith("image/"):
                    return response.content, None
                return None, f"alignment_snapshot_http_{response.status_code}"
        except httpx.TimeoutException:
            return None, "alignment_snapshot_timeout"
        except httpx.RequestError:
            return None, "alignment_snapshot_request_error"
        return None, "alignment_snapshot_unavailable"

    async def get_recording_snapshot_with_error(
        self, camera: str, frame_time: float, timeout: float = 5.0
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Fetch one native-resolution frame without downloading a recording clip."""
        from urllib.parse import quote

        if (
            not isinstance(camera, str)
            or not camera.strip()
            or camera in {".", ".."}
            or isinstance(frame_time, bool)
            or not isinstance(frame_time, (int, float))
            or not math.isfinite(frame_time)
            or frame_time <= 0
        ):
            return None, "recording_snapshot_invalid_input"
        try:
            response = await self.get(
                f"api/{quote(camera, safe='')}/recordings/{frame_time}/snapshot.png", timeout=timeout
            )
            if response.status_code == 200 and response.headers.get("content-type", "").startswith("image/"):
                return response.content, None
            return None, f"recording_snapshot_http_{response.status_code}"
        except httpx.TimeoutException:
            return None, "recording_snapshot_timeout"
        except httpx.RequestError:
            return None, "recording_snapshot_request_error"

    async def get_thumbnail(self, event_id: str) -> Optional[bytes]:
        """Fetch thumbnail image for an event."""
        try:
            resp = await self.get(f"api/events/{event_id}/thumbnail.jpg")
            if resp.status_code == 200:
                return resp.content
        except Exception as e:
            log.error("Error fetching thumbnail", event_id=event_id, error=safe_connection_error(e))
        return None

    async def get_event(self, event_id: str) -> Optional[dict]:
        """Fetch event details."""
        try:
            resp = await self.get(f"api/events/{event_id}")
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            log.error("Error fetching event", event_id=event_id, error=safe_connection_error(e))
        return None

    async def get_event_with_error(self, event_id: str, timeout: float = 10.0) -> tuple[Optional[dict], Optional[str]]:
        """Fetch event details with explicit error reason.

        While Frigate as a whole is not answering (starting, or unreachable) the read is
        not sent and `frigate_not_ready` is returned: one condition, reported once by the
        readiness gate rather than once per event. Callers treat it like any transient
        failure and ask again.
        """
        if not await self.readiness.admit():
            self.readiness.note_deferred()
            return None, FRIGATE_NOT_READY
        try:
            resp = await self.get(f"api/events/{event_id}", timeout=timeout)
            if resp.status_code == 200:
                self.readiness.note_answered()
                return resp.json(), None
            if resp.status_code == 404:
                self.readiness.note_answered()
                # Expected once Frigate's retention passes the event by, and
                # permanent when it does. The caller decides whether a given
                # sighting is worth reporting; see `frigate_event_absence`.
                log.debug("Event not found", event_id=event_id)
                return None, "event_not_found"
            if resp.status_code >= 500 and await self.readiness.failure_is_not_ready(NOT_READY_SERVER_ERROR):
                self.readiness.note_deferred()
                return None, FRIGATE_NOT_READY
            log.warning("Failed to fetch event", event_id=event_id, status=resp.status_code)
            return None, f"event_http_{resp.status_code}"
        except httpx.TimeoutException:
            if await self.readiness.failure_is_not_ready(NOT_READY_TIMEOUT):
                self.readiness.note_deferred()
                return None, FRIGATE_NOT_READY
            log.warning("Event fetch timed out", event_id=event_id)
            return None, "event_timeout"
        except httpx.RequestError as e:
            if await self.readiness.failure_is_not_ready(NOT_READY_CONNECTION):
                self.readiness.note_deferred()
                return None, FRIGATE_NOT_READY
            log.error("Error fetching event", event_id=event_id, error=safe_connection_error(e))
            return None, "event_request_error"
        except Exception as e:
            log.error("Unexpected error fetching event", event_id=event_id, error=safe_connection_error(e))
            return None, "event_unknown_error"

    async def set_sublabel(self, event_id: str, sublabel: str, *, score: float | None = None) -> bool:
        """Set sublabel on a Frigate event.

        Args:
            event_id: Frigate event ID
            sublabel: Label to set (Frigate accepts up to 100 characters)
            score: Optional species-classification confidence, distinct from the
                Frigate object detector score.

        Returns:
            True if successful
        """
        try:
            payload: dict[str, object] = {"subLabel": str(sublabel).strip()[:100]}
            if score is not None:
                normalized_score = float(score)
                if math.isfinite(normalized_score) and 0.0 <= normalized_score <= 1.0:
                    payload["subLabelScore"] = normalized_score
            resp = await self.post(f"api/events/{event_id}/sub_label", json=payload, timeout=10.0)
            return resp.status_code == 200
        except Exception as e:
            log.error("Failed to set sublabel", event_id=event_id, error=safe_connection_error(e))
            return False

    async def get_config(self, timeout: float = 30.0) -> Optional[dict]:
        """Fetch Frigate configuration."""
        try:
            resp = await self.get("api/config", timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            log.error("Error fetching Frigate config", error=safe_connection_error(e))
        return None

    def get_camera_recording_clip_url(self, camera: str, after: int, before: int) -> str:
        """Build the Frigate camera clip URL for a recording time window."""
        return f"{self.base_url}/api/{camera}/start/{after}/end/{before}/clip.mp4"

    async def list_events(
        self,
        after: Optional[float] = None,
        before: Optional[float] = None,
        label: Optional[str] = None,
        camera: Optional[str] = None,
        has_snapshot: bool = True,
        limit: int = 100,
    ) -> list[dict]:
        """List events from Frigate.

        Args:
            after: Start timestamp (Unix)
            before: End timestamp (Unix)
            label: Filter by label (e.g., 'bird')
            camera: Filter by camera name
            has_snapshot: Only events with snapshots
            limit: Max events to return

        Returns:
            List of event dictionaries from a confirmed HTTP 200 response.

        Raises:
            FrigateEventsFetchError: Frigate is unreachable, rejects the query,
                or returns a payload that cannot safely be treated as an event list.
        """
        params = {"limit": limit}
        if after is not None:
            params["after"] = after
        if before is not None:
            params["before"] = before
        if label:
            params["label"] = label
        if camera:
            params["camera"] = camera
        if has_snapshot:
            params["has_snapshot"] = 1

        try:
            resp = await self.get("api/events", params=params)
        except httpx.TimeoutException as exc:
            log.warning("Frigate event history request timed out", camera=camera)
            raise FrigateEventsFetchError("Frigate event history request timed out") from exc
        except httpx.RequestError as exc:
            log.warning("Frigate event history request failed", camera=camera, error_type=type(exc).__name__)
            raise FrigateEventsFetchError("Frigate event history is unreachable") from exc
        except Exception as exc:
            log.error("Unexpected Frigate event history failure", camera=camera, error_type=type(exc).__name__)
            raise FrigateEventsFetchError("Frigate event history request failed") from exc

        if resp.status_code != 200:
            log.warning("Frigate event history returned an error", camera=camera, status=resp.status_code)
            raise FrigateEventsFetchError(f"Frigate event history request failed (HTTP {resp.status_code})")

        try:
            payload = resp.json()
        except ValueError as exc:
            log.warning("Frigate event history returned invalid JSON", camera=camera)
            raise FrigateEventsFetchError("Frigate returned an invalid event history payload") from exc
        if not isinstance(payload, list) or any(not isinstance(event, dict) for event in payload):
            log.warning("Frigate event history returned an unexpected payload", camera=camera)
            raise FrigateEventsFetchError("Frigate returned an invalid event history payload")
        return payload

    async def close(self):
        """Close the HTTP client and release resources."""
        if self._client:
            await self._client.aclose()
            self._client = None


# Global singleton instance
frigate_client = FrigateClient()
