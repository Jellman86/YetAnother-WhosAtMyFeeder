import structlog
import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Deque
from dataclasses import dataclass
from collections import deque
from app.config import settings
from app.database import get_db
from app.repositories.audio_history_repository import AudioHistoryRepository
from app.services.broadcaster import broadcaster
from app.utils.birdnet_payload import extract_birdnet_id

log = structlog.get_logger()

# Sent to owner pages when a new call is stored. An invalidation only: it carries no detection.
AUDIO_DETECTED = "audio_detected"


@dataclass
class AudioDetection:
    timestamp: datetime
    species: str
    confidence: float
    sensor_id: Optional[str]
    raw_data: dict
    scientific_name: Optional[str] = None
    source_event_id: Optional[str] = None
    database_id: Optional[int] = None


# Backstop only: a day of ordinary feeder audio is far below this. It bounds a
# payload storm inside the retention window so the buffer cannot grow without
# limit between expiries (#314).
MAX_BUFFER_ENTRIES = 100_000


def _build_source_event_id(sensor_id: str | None, raw_data: dict | None) -> str | None:
    """Build a source-scoped identity that remains stable across MQTT redelivery."""
    detection_id = extract_birdnet_id(raw_data)
    if detection_id is None:
        return None
    source = (sensor_id or "unknown").strip().casefold() or "unknown"
    return f"{source}:{detection_id}"


class AudioService:
    def __init__(self):
        # Store recent audio detections in memory for correlation. The set
        # mirrors the buffered source identities so a broker redelivery is
        # refused in constant time rather than by rescanning a day of entries.
        self._buffer: Deque[AudioDetection] = deque()
        self._buffered_source_ids: set[str] = set()
        # Get buffer duration from settings (convert hours to minutes)
        buffer_minutes = settings.frigate.audio_buffer_hours * 60
        self._buffer_duration = timedelta(minutes=buffer_minutes)
        self._lock = asyncio.Lock()
        log.info(
            "AudioService initialized",
            buffer_duration_hours=settings.frigate.audio_buffer_hours,
            correlation_window_seconds=settings.frigate.audio_correlation_window_seconds,
        )

    def buffer_size(self) -> int:
        """How many detections the correlation buffer currently holds.

        The buffer keeps up to a day of raw payloads in memory, so its size is
        a memory-attribution reading (#314).
        """
        return len(self._buffer)

    @staticmethod
    def _extract_birdnet_mapping_key(data: dict) -> Optional[str]:
        """Return the canonical BirdNET source key used for camera mapping.

        Hard switch semantics:
        - Prefer stable source names (`nm`, `sourceName`, `Source.displayName`)
        - Fall back to ID-style values for malformed/older payloads
        """
        source = data.get("Source")
        source = source if isinstance(source, dict) else {}

        candidates = (
            data.get("nm"),
            data.get("sourceName"),
            source.get("displayName"),
            data.get("sourceId"),
            data.get("src"),
            data.get("id"),
            data.get("sensor_id"),
            source.get("id"),
        )
        for value in candidates:
            if isinstance(value, str):
                value = value.strip()
                if value:
                    return value
        return None

    @staticmethod
    def _normalize_mapping_key(value: Optional[str]) -> Optional[str]:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        if not normalized:
            return None
        return normalized.casefold()

    @classmethod
    def _parse_expected_mapping_keys(cls, expected_sensor_id: Optional[str]) -> tuple[bool, set[str]]:
        if not isinstance(expected_sensor_id, str):
            return False, set()

        tokens = [cls._normalize_mapping_key(token) for token in re.split(r"[,\n;|]+", expected_sensor_id)]
        normalized_keys = {token for token in tokens if token}
        if "*" in normalized_keys:
            return True, set()
        return False, normalized_keys

    @staticmethod
    def _expected_sensor_mapping(camera_name: Optional[str]) -> Optional[str]:
        """Resolve mapping semantics without treating a missing camera mapping as global.

        A lookup with no camera is intentionally global. A named camera must be
        explicitly mapped, with ``*`` remaining the only wildcard value.
        """
        if not camera_name:
            return "*"
        mapping = settings.frigate.camera_audio_mapping or {}
        return mapping.get(camera_name)

    @classmethod
    def _extract_birdnet_source_keys(cls, data: dict | None) -> set[str]:
        source = data.get("Source") if isinstance(data, dict) else None
        source = source if isinstance(source, dict) else {}

        keys: set[str] = set()
        for candidate in (
            data.get("nm") if isinstance(data, dict) else None,
            data.get("sourceName") if isinstance(data, dict) else None,
            source.get("displayName"),
            data.get("src") if isinstance(data, dict) else None,
            data.get("sourceId") if isinstance(data, dict) else None,
            source.get("id"),
            data.get("id") if isinstance(data, dict) else None,
            data.get("sensor_id") if isinstance(data, dict) else None,
        ):
            normalized = cls._normalize_mapping_key(candidate)
            if normalized:
                keys.add(normalized)
        return keys

    @classmethod
    def _camera_mapping_matches_detection(cls, expected_sensor_id: Optional[str], detection: AudioDetection) -> bool:
        wildcard, expected_keys = cls._parse_expected_mapping_keys(expected_sensor_id)
        if wildcard:
            return True

        detection_keys: set[str] = set()
        normalized_sensor = cls._normalize_mapping_key(detection.sensor_id)
        if normalized_sensor:
            detection_keys.add(normalized_sensor)
        detection_keys.update(cls._extract_birdnet_source_keys(detection.raw_data))
        return bool(expected_keys.intersection(detection_keys))

    async def add_detection(self, data: dict, *, diagnostic: bool = False) -> bool:
        """Ingest and persist a detection from MQTT.

        Returns ``True`` only after the detection has reached both the correlation
        buffer and durable storage. MQTT callers may ignore the result, while
        diagnostics use it to avoid reporting a queued or failed write as success.
        A diagnostic proves insert/delete access, then removes its synthetic row and
        buffer entry so it cannot confirm a real visual detection. Failed persistence
        is not buffered: an unavailable database cannot rule out a removal tombstone.
        """
        try:
            # Use UTC timezone-aware datetime by default
            timestamp = datetime.now(timezone.utc)
            # Handle standard BirdNET format (camelCase) and BirdNET-Go format (PascalCase)
            species = data.get("comName", data.get("species"))
            if not species:
                species = data.get("CommonName", data.get("ScientificName", "Unknown"))

            confidence = data.get("score", data.get("confidence"))
            if confidence is None:
                confidence = data.get("Confidence", 0.0)

            # Persist-time confidence gate: optionally ignore low-confidence audio
            # detections entirely (neither buffered for correlation nor stored).
            # Default 0.0 keeps everything, so this is opt-in and backwards-safe.
            min_confidence = settings.frigate.audio_min_confidence
            if min_confidence > 0 and float(confidence) < min_confidence:
                log.debug(
                    "Audio detection below minimum confidence; ignoring",
                    species=species,
                    confidence=confidence,
                    min_confidence=min_confidence,
                )
                return False

            # Canonical BirdNET source key for camera mapping (prefer stable source names)
            sensor_id = self._extract_birdnet_mapping_key(data)

            # Resolve scientific name for robust matching across languages
            scientific_name = data.get("ScientificName")
            if not scientific_name:
                try:
                    from app.services.taxonomy.taxonomy_service import taxonomy_service

                    taxonomy = await taxonomy_service.get_names(species)
                    # A miss hands back the call's own name; it is not a scientific name (#1166).
                    scientific_name = None if taxonomy.get("is_not_found") else taxonomy.get("scientific_name")
                except Exception as e:
                    # Keep ingesting audio events even if taxonomy lookup is unavailable.
                    scientific_name = None
                    log.warning(
                        "Failed to resolve audio taxonomy; using raw species name", species=species, error=str(e)
                    )

            # If timestamp provided in payload, use it
            ts_raw = data.get("timestamp") or data.get("ts")
            if ts_raw:
                try:
                    # Create timezone-aware timestamp from Unix timestamp (assumed UTC)
                    timestamp = datetime.fromtimestamp(float(ts_raw), tz=timezone.utc)
                except Exception:
                    pass
            else:
                # Try ISO format from BirdNET-Go (BeginTime)
                iso_ts = data.get("BeginTime") or data.get("EndTime")
                if iso_ts:
                    try:
                        # Handle potential trailing 'Z' or extra precision
                        timestamp = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
                        # Ensure timezone-aware (if naive, assume UTC)
                        if timestamp.tzinfo is None:
                            timestamp = timestamp.replace(tzinfo=timezone.utc)
                    except Exception:
                        pass

            source_event_id = _build_source_event_id(sensor_id, data)
            detection = AudioDetection(
                timestamp=timestamp,
                species=species,
                confidence=float(confidence),
                sensor_id=sensor_id,
                raw_data=data,
                scientific_name=scientific_name,
                source_event_id=source_event_id,
            )

            try:
                async with get_db() as db:
                    repo = AudioHistoryRepository(db)
                    detection_id, inserted = await repo.insert_audio_detection_idempotent(
                        timestamp=timestamp,
                        species=species,
                        confidence=float(confidence),
                        sensor_id=sensor_id,
                        raw_data=data,
                        scientific_name=scientific_name,
                        source_event_id=source_event_id,
                    )
                    if diagnostic:
                        if not inserted:
                            raise RuntimeError("Diagnostic audio identity already existed")
                        if not await repo.delete_audio_detection(detection_id):
                            raise RuntimeError("Diagnostic audio row could not be removed")
            except Exception as e:
                log.warning("Failed to persist audio detection", error=str(e))
                return False

            if diagnostic:
                return True

            detection.database_id = detection_id
            async with self._lock:
                # Serialize the visibility check with removal so an in-flight MQTT
                # replay cannot append after its record was hidden.
                async with get_db() as db:
                    if not await AudioHistoryRepository(db).audio_detection_is_visible(detection_id):
                        return True
                buffered = self._append_to_buffer_once(detection)
                log.info(
                    "Audio detection persisted and added to correlation buffer",
                    species=species,
                    scientific=scientific_name,
                    confidence=confidence,
                    sensor_id=sensor_id,
                    ts=timestamp.isoformat(),
                    buffer_len=len(self._buffer),
                    inserted=inserted,
                    buffered=buffered,
                )

            if inserted:
                await self._announce_new_call()
            return True

        except Exception as e:
            log.error("Failed to process audio detection", error=str(e))
            return False

    @staticmethod
    async def _announce_new_call() -> None:
        """Tell open owner pages a call was heard, so they read it instead of polling for it.

        The message carries no detection: pages read the history routes, which apply the
        owner's visibility rules. Guests never receive this type.
        """
        try:
            await broadcaster.broadcast({"type": AUDIO_DETECTED})
        except Exception as e:
            # The call is stored; a page that missed the message reads it on its next refresh.
            log.warning("Failed to announce audio detection", error=str(e))

    async def set_hidden(self, detection_id: int, hidden: bool) -> bool:
        async with self._lock:
            restored = None
            async with get_db() as db:
                repo = AudioHistoryRepository(db)
                found = await repo.set_audio_hidden(detection_id, hidden)
                if found and not hidden:
                    restored = await repo.get_audio_detection_for_correlation(detection_id)
            if found and hidden:
                self._buffer = deque(item for item in self._buffer if item.database_id != detection_id)
                self._buffered_source_ids = {item.source_event_id for item in self._buffer if item.source_event_id}
            elif restored and not any(item.database_id == detection_id for item in self._buffer):
                detection = AudioDetection(**restored)
                if detection.timestamp.tzinfo is None:
                    detection.timestamp = detection.timestamp.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - detection.timestamp <= self._buffer_duration:
                    self._append_to_buffer_once(detection)
                    # Undo may restore an older call; preserve chronological expiry.
                    self._buffer = deque(sorted(self._buffer, key=lambda item: item.timestamp))
            return found

    async def set_hidden_bulk(self, detection_ids: list[int], hidden: bool) -> list[int]:
        """Hide or restore many audio detections in one transaction and update the correlation buffer."""
        async with self._lock:
            restored_rows: list[dict] = []
            async with get_db() as db:
                repo = AudioHistoryRepository(db)
                updated_ids = await repo.set_audio_hidden_bulk(detection_ids, hidden)
                if updated_ids and not hidden:
                    for det_id in updated_ids:
                        restored = await repo.get_audio_detection_for_correlation(det_id)
                        if restored is not None:
                            restored_rows.append(restored)
            if updated_ids and hidden:
                hidden_set = set(updated_ids)
                self._buffer = deque(item for item in self._buffer if item.database_id not in hidden_set)
                self._buffered_source_ids = {item.source_event_id for item in self._buffer if item.source_event_id}
            elif restored_rows:
                existing_db_ids = {item.database_id for item in self._buffer if item.database_id is not None}
                now = datetime.now(timezone.utc)
                added = False
                for restored in restored_rows:
                    det_id = restored.get("database_id")
                    if det_id in existing_db_ids:
                        continue
                    detection = AudioDetection(**restored)
                    if detection.timestamp.tzinfo is None:
                        detection.timestamp = detection.timestamp.replace(tzinfo=timezone.utc)
                    if now - detection.timestamp <= self._buffer_duration:
                        self._append_to_buffer_once(detection)
                        existing_db_ids.add(det_id)
                        added = True
                if added:
                    self._buffer = deque(sorted(self._buffer, key=lambda item: item.timestamp))
            return updated_ids

    def _append_to_buffer_once(self, detection: AudioDetection) -> bool:
        """Add one correlation observation without duplicating a broker redelivery."""
        self._cleanup_buffer()
        if detection.source_event_id and detection.source_event_id in self._buffered_source_ids:
            return False
        while len(self._buffer) >= MAX_BUFFER_ENTRIES:
            self._discard_oldest()
            log.warning("Audio buffer at capacity, dropped oldest entry", capacity=MAX_BUFFER_ENTRIES)
        self._buffer.append(detection)
        if detection.source_event_id:
            self._buffered_source_ids.add(detection.source_event_id)
        return True

    def _discard_oldest(self) -> None:
        oldest = self._buffer.popleft()
        if oldest.source_event_id:
            self._buffered_source_ids.discard(oldest.source_event_id)

    def _cleanup_buffer(self):
        """Drop entries older than the retention window.

        Entries are stamped with their ingest time, so the deque is ordered and
        expiry pops from the left instead of rebuilding the whole buffer on
        every append and lookup, which at a day of audio traffic was pure
        allocation churn (#314).
        """
        now = datetime.now(timezone.utc)
        cutoff_seconds = self._buffer_duration.total_seconds()
        removed_count = 0
        while self._buffer:
            ts = self._buffer[0].timestamp
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if (now - ts).total_seconds() <= cutoff_seconds:
                break
            self._discard_oldest()
            removed_count += 1

        if removed_count > 0:
            log.info("Cleaned up audio buffer", removed=removed_count, remaining=len(self._buffer))

    async def find_match(
        self, target_time: datetime, camera_name: str = None, window_seconds: int = None
    ) -> Optional[AudioDetection]:
        """Find an audio detection matching the visual timestamp and camera.

        Args:
            target_time: Timestamp of the visual detection
            camera_name: Name of the Frigate camera (used for mapping)
            window_seconds: Match window in seconds (defaults to settings value)
        """
        if window_seconds is None:
            window_seconds = settings.frigate.audio_correlation_window_seconds
        async with self._lock:
            self._cleanup_buffer()  # Clean before matching

            # Determine which sensor ID we are looking for based on camera mapping
            expected_sensor_id = self._expected_sensor_mapping(camera_name)

            best_match = None
            highest_score = 0.0

            # Ensure target_time is timezone-aware (assume UTC if naive)
            if target_time.tzinfo is None:
                target_time = target_time.replace(tzinfo=timezone.utc)

            for detection in self._buffer:
                # Match against normalized sensor keys, with raw payload fallbacks for legacy IDs.
                if not self._camera_mapping_matches_detection(expected_sensor_id, detection):
                    continue

                # Ensure detection timestamp is timezone-aware (assume UTC if naive)
                det_ts = detection.timestamp
                if det_ts.tzinfo is None:
                    det_ts = det_ts.replace(tzinfo=timezone.utc)

                delta = abs((det_ts - target_time).total_seconds())
                if delta <= window_seconds:
                    if detection.confidence > highest_score:
                        highest_score = detection.confidence
                        best_match = detection

            return best_match

    async def correlate_species(
        self,
        target_time: datetime,
        species_name: str,
        camera_name: str = None,
        window_seconds: int = None,
        taxonomy: dict | None = None,
    ) -> tuple[bool, Optional[str], Optional[float]]:
        """Check if a specific species has audio confirmation at target time.

        This is used during reclassification to re-correlate audio with the new species.

        Args:
            target_time: Timestamp of the visual detection
            species_name: Scientific or common name to match against
            camera_name: Name of the Frigate camera (used for mapping)
            window_seconds: Match window in seconds (defaults to settings value)
            taxonomy: Already resolved scientific and common names, when available

        Returns:
            Tuple of (audio_confirmed, audio_species, audio_score)
            - If match found: (True, matched_species_name, confidence)
            - If no match: (False, None, None)
        """
        if window_seconds is None:
            window_seconds = settings.frigate.audio_correlation_window_seconds

        # Callers that just resolved taxonomy can lend that identity rather than
        # looking it up again while they hold a pooled database connection.
        if taxonomy is None:
            try:
                from app.services.taxonomy.taxonomy_service import taxonomy_service

                taxonomy = await taxonomy_service.get_names(species_name)
            except Exception as e:
                log.warning(
                    "Audio correlation taxonomy lookup failed; falling back to raw names",
                    species=species_name,
                    error=str(e),
                )
                taxonomy = {}

        target_query = (species_name or "").lower().strip()
        target_scientific = (taxonomy.get("scientific_name") or species_name or "").lower().strip()
        target_common = (taxonomy.get("common_name") or species_name or "").lower().strip()

        async with self._lock:
            self._cleanup_buffer()

            # Determine which sensor ID we are looking for based on camera mapping
            expected_sensor_id = self._expected_sensor_mapping(camera_name)

            # Ensure target_time is timezone-aware (assume UTC if naive)
            if target_time.tzinfo is None:
                target_time = target_time.replace(tzinfo=timezone.utc)

            best_match = None
            highest_score = 0.0

            for detection in self._buffer:
                # Match against normalized sensor keys, with raw payload fallbacks for legacy IDs.
                if not self._camera_mapping_matches_detection(expected_sensor_id, detection):
                    continue

                # Ensure detection timestamp is timezone-aware (assume UTC if naive)
                det_ts = detection.timestamp
                if det_ts.tzinfo is None:
                    det_ts = det_ts.replace(tzinfo=timezone.utc)

                # Check if time window matches
                delta = abs((det_ts - target_time).total_seconds())
                if delta > window_seconds:
                    continue

                # Match against multiple fields for cross-language robustness
                audio_species = detection.species.lower().strip()
                audio_scientific = (detection.scientific_name or "").lower().strip()

                matches = (
                    audio_species == target_query
                    or audio_species == target_scientific
                    or audio_species == target_common
                    or (
                        audio_scientific
                        and (
                            audio_scientific == target_query
                            or audio_scientific == target_scientific
                            or audio_scientific == target_common
                        )
                    )
                )

                if matches:
                    if detection.confidence > highest_score:
                        highest_score = detection.confidence
                        best_match = detection

            if best_match:
                log.info(
                    "Audio correlation match found",
                    query=species_name,
                    target_sci=target_scientific,
                    audio_species=best_match.species,
                    audio_sci=best_match.scientific_name,
                    confidence=best_match.confidence,
                    time_delta_sec=abs((best_match.timestamp - target_time).total_seconds()),
                )
                return (True, best_match.species, best_match.confidence)
            else:
                log.debug(
                    "No audio correlation found",
                    species=species_name,
                    target_time=target_time.isoformat(),
                    window_seconds=window_seconds,
                    buffer_size=len(self._buffer),
                )
                return (False, None, None)

    async def get_recent_detections(self, limit: int = 10) -> list[dict]:
        """Get the most recent audio detections from the buffer."""
        async with self._lock:
            self._cleanup_buffer()  # Clean before returning to UI
            # Sort by timestamp descending
            sorted_detections = sorted(self._buffer, key=lambda x: x.timestamp, reverse=True)
            return [
                {
                    "timestamp": d.timestamp.isoformat(),
                    "species": d.species,
                    "confidence": d.confidence,
                    "sensor_id": d.sensor_id,
                    "scientific_name": d.scientific_name,
                    "birdnet_id": extract_birdnet_id(d.raw_data),
                }
                for d in sorted_detections[:limit]
            ]

    async def get_detections_near(
        self, target_time: datetime, camera_name: str | None = None, window_seconds: int | None = None, limit: int = 5
    ) -> list[dict]:
        """Get audio detections within a time window around a target timestamp."""
        if window_seconds is None:
            window_seconds = 300

        async with self._lock:
            self._cleanup_buffer()

            expected_sensor_id = None
            if camera_name and settings.frigate.camera_audio_mapping:
                expected_sensor_id = settings.frigate.camera_audio_mapping.get(camera_name)

            if target_time.tzinfo is None:
                target_time = target_time.replace(tzinfo=timezone.utc)

            matches: list[tuple[float, AudioDetection]] = []
            for detection in self._buffer:
                if not self._camera_mapping_matches_detection(expected_sensor_id, detection):
                    continue

                det_ts = detection.timestamp
                if det_ts.tzinfo is None:
                    det_ts = det_ts.replace(tzinfo=timezone.utc)

                delta = (det_ts - target_time).total_seconds()
                if abs(delta) <= window_seconds:
                    matches.append((delta, detection))

            matches.sort(key=lambda item: (abs(item[0]), -item[1].confidence))
            return [
                {
                    "timestamp": d.timestamp.isoformat(),
                    "species": d.species,
                    "confidence": d.confidence,
                    "sensor_id": d.sensor_id,
                    "offset_seconds": int(delta),
                }
                for delta, d in matches[:limit]
            ]


audio_service = AudioService()
