import json
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from app.services.audio.audio_service import AudioService, AudioDetection
from app.database import get_db
from app.repositories.audio_history_repository import AudioHistoryRepository


@pytest.fixture
def audio_service():
    # Mock settings to avoid reading from config file
    with (
        patch("app.services.audio.audio_service.settings") as mock_settings,
        patch("app.services.taxonomy.taxonomy_service.taxonomy_service.get_names") as mock_get_names,
    ):
        mock_settings.frigate.audio_buffer_hours = 0.083  # ~5 minutes
        mock_settings.frigate.audio_correlation_window_seconds = 10
        mock_settings.frigate.audio_min_confidence = 0.0  # default: store everything
        # Mock successful taxonomy lookup
        mock_get_names.return_value = {"scientific_name": "Scientific Name", "common_name": "Common Name"}
        service = AudioService()
        yield service


@pytest.mark.asyncio
async def test_add_detection_basic(audio_service):
    data = {"species": "Cardinal", "confidence": 0.85, "sensor_id": "mic1"}
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.species == "Cardinal"
    assert det.confidence == 0.85
    assert det.sensor_id == "mic1"
    assert det.timestamp.tzinfo == timezone.utc


@pytest.mark.asyncio
async def test_diagnostic_detection_proves_storage_then_removes_synthetic_evidence(audio_service):
    species = "Diagnostic-only Blue Tit"

    result = await audio_service.add_detection(
        {
            "species": species,
            "ScientificName": "Cyanistes caeruleus",
            "confidence": 0.95,
            "timestamp": datetime.now(timezone.utc).timestamp(),
        },
        diagnostic=True,
    )

    assert result is True
    assert len(audio_service._buffer) == 0
    async with get_db() as db:
        async with db.execute(
            "SELECT COUNT(*) FROM audio_detections WHERE species = ?",
            (species,),
        ) as cursor:
            assert (await cursor.fetchone())[0] == 0


@pytest.mark.asyncio
async def test_add_detection_birdnet_go_format(audio_service):
    # Use a time that won't be cleaned up (10 seconds ago)
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
    data = {"comName": "Blue Jay", "score": 0.9, "id": "sensor_A", "BeginTime": ts}
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.species == "Blue Jay"
    assert det.confidence == 0.9
    assert det.sensor_id == "sensor_A"
    # Allow some precision difference in comparison
    assert abs((det.timestamp - (now - timedelta(seconds=10))).total_seconds()) < 1


@pytest.mark.asyncio
async def test_add_detection_deduplicates_birdnet_redelivery_by_source_and_id(audio_service):
    payload = {
        "detectionId": 4242,
        "nm": "BirdCam",
        "CommonName": "Robin",
        "ScientificName": "Erithacus rubecula",
        "Confidence": 0.91,
        "BeginTime": datetime.now(timezone.utc).isoformat(),
    }

    assert await audio_service.add_detection(payload) is True
    assert await audio_service.add_detection(payload) is True

    assert len(audio_service._buffer) == 1
    async with get_db() as db:
        async with db.execute(
            "SELECT COUNT(*) FROM audio_detections WHERE source_event_id = ?",
            ("birdcam:4242",),
        ) as cursor:
            assert (await cursor.fetchone())[0] == 1


@pytest.mark.asyncio
async def test_add_detection_waits_for_durable_visibility_before_buffering_a_retry(audio_service):
    payload = {
        "detectionId": 4343,
        "nm": "BirdCam",
        "CommonName": "Robin",
        "ScientificName": "Erithacus rubecula",
        "Confidence": 0.91,
        "BeginTime": datetime.now(timezone.utc).isoformat(),
    }

    with patch("app.services.audio.audio_service.get_db", side_effect=RuntimeError("database unavailable")):
        assert await audio_service.add_detection(payload) is False
    assert len(audio_service._buffer) == 0

    assert await audio_service.add_detection(payload) is True
    assert len(audio_service._buffer) == 1


@pytest.mark.asyncio
async def test_cleanup_buffer_pops_expired_entries_from_the_head(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer_duration = timedelta(minutes=1)
    audio_service._buffer.extend(
        [
            AudioDetection(now - timedelta(minutes=5), "Old Bird", 0.8, "mic", {}),
            AudioDetection(now, "Recent Bird", 0.8, "mic", {}),
        ]
    )

    audio_service._cleanup_buffer()

    assert [item.species for item in audio_service._buffer] == ["Recent Bird"]


@pytest.mark.asyncio
async def test_a_clock_step_straggler_is_dropped_once_it_reaches_the_head(audio_service):
    """Entries are stamped at ingest, so the buffer is ordered; only a clock
    step can put an expired stamp behind a fresh one. Such a straggler is
    retained until the entries ahead of it expire — bounded by the window,
    never held forever (#314)."""
    now = datetime.now(timezone.utc)
    audio_service._buffer_duration = timedelta(minutes=1)
    fresh_head = AudioDetection(now, "Recent Bird", 0.8, "mic", {})
    straggler = AudioDetection(now - timedelta(minutes=5), "Late old Bird", 0.8, "mic", {})
    audio_service._buffer.extend([fresh_head, straggler])

    audio_service._cleanup_buffer()
    assert len(audio_service._buffer) == 2  # bounded retention, behind a fresh head

    fresh_head.timestamp = now - timedelta(minutes=2)  # the head expires
    audio_service._cleanup_buffer()
    assert len(audio_service._buffer) == 0


@pytest.mark.asyncio
async def test_add_detection_prefers_birdnet_nm_for_mapping_key(audio_service):
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    data = {
        "src": "rtsp_deadbeef",
        "nm": "BirdCam",
        "CommonName": "Dunnock",
        "Confidence": 0.8,
        "BeginTime": ts,
    }
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.sensor_id == "BirdCam"


@pytest.mark.asyncio
async def test_add_detection_uses_source_display_name_when_nm_missing(audio_service):
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    data = {
        "Source": {"id": "rtsp_1234abcd", "displayName": "Garden Mic"},
        "CommonName": "Dunnock",
        "Confidence": 0.8,
        "BeginTime": ts,
    }
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.sensor_id == "Garden Mic"


@pytest.mark.asyncio
async def test_add_detection_uses_birdnet_source_name_when_nested_source_missing(audio_service):
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    data = {
        "sourceName": "Patio Mic",
        "sourceId": "rtsp_1234abcd",
        "CommonName": "Dunnock",
        "Confidence": 0.8,
        "BeginTime": ts,
    }
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.sensor_id == "Patio Mic"


@pytest.mark.asyncio
async def test_add_detection_falls_back_to_id_when_name_fields_missing(audio_service):
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    data = {
        "id": "rtsp_fallbackid",
        "CommonName": "Dunnock",
        "Confidence": 0.8,
        "BeginTime": ts,
    }
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.sensor_id == "rtsp_fallbackid"


@pytest.mark.asyncio
async def test_add_detection_falls_back_to_source_id_when_name_fields_missing(audio_service):
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    data = {
        "sourceId": "rtsp_livepayload",
        "CommonName": "House Sparrow",
        "Confidence": 0.91,
        "BeginTime": ts,
    }
    await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.sensor_id == "rtsp_livepayload"


@pytest.mark.asyncio
async def test_cleanup_buffer(audio_service):
    # Set buffer to 1 minute for test
    audio_service._buffer_duration = timedelta(minutes=1)

    # Old detection
    old_det = AudioDetection(
        timestamp=datetime.now(timezone.utc) - timedelta(minutes=2),
        species="Old Bird",
        confidence=0.5,
        sensor_id="mic1",
        raw_data={},
    )
    # New detection
    new_det = AudioDetection(
        timestamp=datetime.now(timezone.utc), species="New Bird", confidence=0.9, sensor_id="mic1", raw_data={}
    )

    audio_service._buffer.append(old_det)
    audio_service._buffer.append(new_det)

    assert len(audio_service._buffer) == 2
    audio_service._cleanup_buffer()
    assert len(audio_service._buffer) == 1
    assert audio_service._buffer[0].species == "New Bird"


@pytest.mark.asyncio
async def test_find_match(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(timestamp=now, species="Robin", confidence=0.95, sensor_id="mic1", raw_data={})
    audio_service._buffer.append(det)

    # Match within window
    match = await audio_service.find_match(now + timedelta(seconds=5), window_seconds=10)
    assert match is not None
    assert match.species == "Robin"

    # No match outside window
    match = await audio_service.find_match(now + timedelta(seconds=20), window_seconds=10)
    assert match is None


@pytest.mark.asyncio
async def test_find_match_with_camera_mapping(audio_service):
    now = datetime.now(timezone.utc)
    det1 = AudioDetection(timestamp=now, species="Bird A", confidence=0.8, sensor_id="mic1", raw_data={})
    det2 = AudioDetection(timestamp=now, species="Bird B", confidence=0.9, sensor_id="mic2", raw_data={})

    audio_service._buffer.extend([det1, det2])

    # Patch settings where audio_service accesses it
    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "mic2"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Bird B"
        assert match.sensor_id == "mic2"


@pytest.mark.asyncio
async def test_find_match_wildcard(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(timestamp=now, species="Any Bird", confidence=0.8, sensor_id="random_id", raw_data={})
    audio_service._buffer.append(det)

    # Patch settings where audio_service accesses it
    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "*"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Any Bird"


@pytest.mark.asyncio
async def test_unmapped_camera_does_not_match_unrelated_audio(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer.append(
        AudioDetection(timestamp=now, species="Garden Bird", confidence=0.92, sensor_id="Garden Mic", raw_data={})
    )

    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"other-camera": "Garden Mic"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="unmapped-camera")

    assert match is None


@pytest.mark.asyncio
async def test_species_correlation_prefers_matching_species_over_higher_confidence_context(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer.extend(
        [
            AudioDetection(
                timestamp=now,
                species="European Robin",
                confidence=0.99,
                sensor_id="BirdCam",
                raw_data={},
                scientific_name="Erithacus rubecula",
            ),
            AudioDetection(
                timestamp=now,
                species="Blue Tit",
                confidence=0.73,
                sensor_id="BirdCam",
                raw_data={},
                scientific_name="Cyanistes caeruleus",
            ),
        ]
    )

    with (
        patch("app.services.audio.audio_service.settings") as mock_settings,
        patch(
            "app.services.taxonomy.taxonomy_service.taxonomy_service.get_names",
            new=AsyncMock(return_value={"scientific_name": "Cyanistes caeruleus", "common_name": "Blue Tit"}),
        ),
    ):
        mock_settings.frigate.camera_audio_mapping = {"cam1": "BirdCam"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        matched, species, score = await audio_service.correlate_species(now, "Blue Tit", camera_name="cam1")

    assert matched is True
    assert species == "Blue Tit"
    assert score == pytest.approx(0.73)


@pytest.mark.asyncio
async def test_find_match_supports_multi_source_mapping_list(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(timestamp=now, species="Garden Bird", confidence=0.9, sensor_id="Garden Mic", raw_data={})
    audio_service._buffer.append(det)

    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "BirdCam, Garden Mic"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Garden Bird"


@pytest.mark.asyncio
async def test_correlate_species_supports_multi_source_mapping_list(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer.append(
        AudioDetection(
            timestamp=now,
            species="Blue Jay",
            confidence=0.91,
            sensor_id="Garden Mic",
            raw_data={},
            scientific_name=None,
        )
    )
    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "BirdCam, Garden Mic"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        matched, species, score = await audio_service.correlate_species(now, "Blue Jay", camera_name="cam1")

    assert matched is True
    assert species == "Blue Jay"
    assert score == pytest.approx(0.91)


@pytest.mark.asyncio
async def test_find_match_uses_legacy_source_id_from_raw_payload(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(
        timestamp=now, species="Legacy Bird", confidence=0.9, sensor_id="BirdCam", raw_data={"src": "rtsp_legacy_1234"}
    )
    audio_service._buffer.append(det)

    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "rtsp_legacy_1234"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Legacy Bird"


@pytest.mark.asyncio
async def test_find_match_uses_source_name_from_raw_payload(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(
        timestamp=now,
        species="Stable Source Bird",
        confidence=0.9,
        sensor_id="rtsp_1234abcd",
        raw_data={"sourceName": "Patio Mic", "sourceId": "rtsp_1234abcd"},
    )
    audio_service._buffer.append(det)

    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "Patio Mic"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Stable Source Bird"


@pytest.mark.asyncio
async def test_find_match_normalizes_mapping_whitespace_and_case(audio_service):
    now = datetime.now(timezone.utc)
    det = AudioDetection(timestamp=now, species="Case Bird", confidence=0.88, sensor_id="BirdCam", raw_data={})
    audio_service._buffer.append(det)

    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "  birdcam  "}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        match = await audio_service.find_match(now, camera_name="cam1")
        assert match is not None
        assert match.species == "Case Bird"


@pytest.mark.asyncio
async def test_add_detection_survives_taxonomy_lookup_failure(audio_service):
    data = {"species": "Localized Bird", "confidence": 0.77, "sensor_id": "mic1"}
    with patch(
        "app.services.taxonomy.taxonomy_service.taxonomy_service.get_names",
        new=AsyncMock(side_effect=RuntimeError("taxonomy down")),
    ):
        await audio_service.add_detection(data)

    assert len(audio_service._buffer) == 1
    det = audio_service._buffer[0]
    assert det.species == "Localized Bird"
    assert det.scientific_name is None


@pytest.mark.asyncio
async def test_correlate_species_falls_back_to_raw_names_when_taxonomy_lookup_fails(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer.append(
        AudioDetection(
            timestamp=now, species="Blue Jay", confidence=0.91, sensor_id="mic1", raw_data={}, scientific_name=None
        )
    )
    with patch(
        "app.services.taxonomy.taxonomy_service.taxonomy_service.get_names",
        new=AsyncMock(side_effect=RuntimeError("taxonomy down")),
    ):
        matched, species, score = await audio_service.correlate_species(now, "Blue Jay")

    assert matched is True
    assert species == "Blue Jay"
    assert score == pytest.approx(0.91)


@pytest.mark.asyncio
async def test_correlate_species_uses_legacy_source_id_mapping(audio_service):
    now = datetime.now(timezone.utc)
    audio_service._buffer.append(
        AudioDetection(
            timestamp=now,
            species="Blue Jay",
            confidence=0.91,
            sensor_id="BirdCam",
            raw_data={"src": "rtsp_legacy_5678"},
            scientific_name=None,
        )
    )
    with patch("app.services.audio.audio_service.settings") as mock_settings:
        mock_settings.frigate.camera_audio_mapping = {"cam1": "rtsp_legacy_5678"}
        mock_settings.frigate.audio_correlation_window_seconds = 10
        matched, species, score = await audio_service.correlate_species(now, "Blue Jay", camera_name="cam1")

    assert matched is True
    assert species == "Blue Jay"
    assert score == pytest.approx(0.91)


@pytest.mark.asyncio
async def test_add_detection_drops_below_min_confidence():
    with (
        patch("app.services.audio.audio_service.settings") as mock_settings,
        patch("app.services.taxonomy.taxonomy_service.taxonomy_service.get_names") as mock_get_names,
    ):
        mock_settings.frigate.audio_buffer_hours = 0.083  # ~5 minutes
        mock_settings.frigate.audio_correlation_window_seconds = 10
        mock_settings.frigate.audio_min_confidence = 0.5
        mock_get_names.return_value = {"scientific_name": "Scientific Name", "common_name": "Common Name"}
        service = AudioService()

        # Below the threshold: dropped (not buffered, not persisted).
        await service.add_detection({"species": "Sparrow", "confidence": 0.3})
        assert len(service._buffer) == 0

        # At the threshold: kept.
        await service.add_detection({"species": "Robin", "confidence": 0.5})
        assert len(service._buffer) == 1
        assert service._buffer[0].species == "Robin"


@pytest.mark.asyncio
async def test_add_detection_keeps_low_confidence_when_threshold_zero(audio_service):
    # Default threshold (0.0) stores everything, including very low confidence.
    await audio_service.add_detection({"species": "Wren", "confidence": 0.05})
    assert len(audio_service._buffer) == 1
    assert audio_service._buffer[0].species == "Wren"


@pytest.mark.asyncio
async def test_hidden_audio_is_removed_from_buffer_and_cannot_reappear_on_replay(audio_service):
    payload = {
        "detectionId": 478001,
        "nm": "remove-test",
        "CommonName": "Robin",
        "Confidence": 0.95,
        "BeginTime": datetime.now(timezone.utc).isoformat(),
    }
    assert await audio_service.add_detection(payload)
    row_id = audio_service._buffer[0].database_id
    assert await audio_service.set_hidden(row_id, True)
    assert not audio_service._buffer
    assert await audio_service.add_detection(payload)
    assert not audio_service._buffer
    restarted = AudioService()
    assert await restarted.add_detection(payload)
    assert not restarted._buffer
    assert await audio_service.set_hidden(row_id, False)
    assert len(audio_service._buffer) == 1
    assert await audio_service.set_hidden(row_id, False)
    assert len(audio_service._buffer) == 1
    assert await audio_service.add_detection(payload)
    assert len(audio_service._buffer) == 1


@pytest.mark.asyncio
async def test_audio_persistence_failure_cannot_reintroduce_hidden_evidence(audio_service):
    with patch(
        "app.services.audio.audio_service.AudioHistoryRepository.insert_audio_detection_idempotent",
        side_effect=RuntimeError("database unavailable"),
    ):
        assert not await audio_service.add_detection({"species": "Robin", "confidence": 0.9})
    assert not audio_service._buffer


@pytest.mark.asyncio
async def test_removal_wins_against_ingest_waiting_to_append(audio_service):
    import asyncio

    inserted = asyncio.Event()
    resume = asyncio.Event()
    row_ids = []
    original = AudioHistoryRepository.insert_audio_detection_idempotent

    async def paused_insert(repo, **kwargs):
        result = await original(repo, **kwargs)
        row_ids.append(result[0])
        inserted.set()
        await resume.wait()
        return result

    with patch.object(AudioHistoryRepository, "insert_audio_detection_idempotent", paused_insert):
        task = asyncio.create_task(
            audio_service.add_detection({"detectionId": 478002, "species": "Robin", "confidence": 0.9})
        )
        await asyncio.wait_for(inserted.wait(), 2)
        assert await audio_service.set_hidden(row_ids[0], True)
        resume.set()
        assert await task
    assert not audio_service._buffer


@pytest.mark.asyncio
async def test_undo_restores_expired_audio_only_to_history(audio_service):

    async with get_db() as db:
        row_id = await AudioHistoryRepository(db).insert_audio_detection(
            datetime.now(timezone.utc) - timedelta(days=2), "Robin", 0.9, "mic", {}
        )
    assert await audio_service.set_hidden(row_id, True)
    assert await audio_service.set_hidden(row_id, False)
    assert not audio_service._buffer


@pytest.mark.asyncio
async def test_undo_preserves_chronological_buffer_expiry(audio_service):

    now = datetime.now(timezone.utc)
    async with get_db() as db:
        row_id = await AudioHistoryRepository(db).insert_audio_detection(
            now - timedelta(minutes=4), "Older Robin", 0.9, "mic", {}
        )
    await audio_service.add_detection({"species": "Recent Robin", "confidence": 0.9})
    assert await audio_service.set_hidden(row_id, True)
    assert await audio_service.set_hidden(row_id, False)
    assert [item.species for item in audio_service._buffer] == ["Older Robin", "Recent Robin"]
    audio_service._buffer_duration = timedelta(minutes=2)
    audio_service._cleanup_buffer()
    assert [item.species for item in audio_service._buffer] == ["Recent Robin"]


@pytest.mark.asyncio
async def test_a_new_call_is_announced_to_open_pages_once(audio_service):
    payload = {
        "detectionId": 9101,
        "nm": "BirdCam",
        "CommonName": "Wren",
        "ScientificName": "Troglodytes troglodytes",
        "Confidence": 0.88,
        "BeginTime": datetime.now(timezone.utc).isoformat(),
    }
    with patch("app.services.audio.audio_service.broadcaster.broadcast", new_callable=AsyncMock) as broadcast:
        assert await audio_service.add_detection(payload) is True
        # A redelivery of the same call is not a new call.
        assert await audio_service.add_detection(payload) is True

    broadcast.assert_awaited_once_with({"type": "audio_detected"})


@pytest.mark.asyncio
async def test_a_diagnostic_or_ignored_call_is_not_announced(audio_service):
    with patch("app.services.audio.audio_service.broadcaster.broadcast", new_callable=AsyncMock) as broadcast:
        await audio_service.add_detection(
            {"species": "Diagnostic-only Wren", "confidence": 0.9, "timestamp": datetime.now(timezone.utc).timestamp()},
            diagnostic=True,
        )
        with patch("app.services.audio.audio_service.settings") as strict_settings:
            strict_settings.frigate.audio_min_confidence = 0.5
            await audio_service.add_detection({"species": "Faint Wren", "confidence": 0.1})

    broadcast.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_announcement_does_not_fail_the_ingest(audio_service):
    with patch(
        "app.services.audio.audio_service.broadcaster.broadcast",
        new_callable=AsyncMock,
        side_effect=RuntimeError("stream gone"),
    ):
        assert await audio_service.add_detection({"species": "Robin", "confidence": 0.8, "sensor_id": "mic1"}) is True

    assert len(audio_service._buffer) == 1


@pytest.mark.asyncio
async def test_hostile_source_fields_from_mqtt_are_stored_cleaned_and_never_block_ingest(audio_service):
    payload = {
        "detectionId": 4646,
        "SourceNode": "\ud800",
        "sourceId": "rtsp_" + "x" * 5_000,
        "sourceName": "Gar\x00den\nMic",
        "CommonName": "Dunnock",
        "ScientificName": "Prunella modularis",
        "Confidence": 0.8,
        "BeginTime": datetime.now(timezone.utc).isoformat(),
    }

    assert await audio_service.add_detection(payload) is True

    async with get_db() as db:
        async with db.execute(
            "SELECT source_node, source_id, source_name FROM audio_detections WHERE raw_data LIKE ?",
            ('%"detectionId": 4646%',),
        ) as cursor:
            # The over-long id is refused, so the call keeps no name that could join another source.
            assert await cursor.fetchall() == [(None, None, None)]


def _dev_event_key(name: str, detection_id: int) -> str:
    """The key the release before source tracking stored a call under, written out by hand."""
    return f"{name.strip().casefold()}:{detection_id}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"sourceName": "BirdCam"},
        {"sourceName": "North  Feeder"},
        {"sourceName": " Feeder ", "SourceNode": "BirdNET-Go Quark", "sourceId": "rtsp_3af0d74c"},
        {"nm": "Garden Mic", "src": "rtsp_short"},
    ],
)
async def test_an_unchanged_redelivery_after_the_upgrade_finds_the_call_and_keeps_it_hidden(audio_service, fields):
    """Ingest recognises a call exactly as it did before: by the same key, from the same fields."""
    detection_id = 7800 + len(str(fields))
    payload = {
        "detectionId": detection_id,
        "CommonName": "Wren",
        "ScientificName": "Troglodytes troglodytes",
        "Confidence": 0.8,
        **fields,
    }
    name = fields.get("nm") or fields["sourceName"]
    key = _dev_event_key(name, detection_id)
    async with get_db() as db:
        await db.execute("DELETE FROM audio_detections WHERE source_event_id = ?", (key,))
        await db.execute(
            """INSERT INTO audio_detections
               (timestamp, species, confidence, sensor_id, raw_data, source_event_id, is_hidden)
               VALUES (?, 'Wren', 0.8, ?, ?, ?, 1)""",
            ("2026-11-01 08:00:00", name.strip(), json.dumps(payload), key),
        )
        await db.commit()

    assert await audio_service.add_detection(payload) is True

    async with get_db() as db:
        async with db.execute(
            "SELECT COUNT(*), MIN(is_hidden) FROM audio_detections WHERE raw_data LIKE ?",
            (f'%"detectionId": {detection_id}%',),
        ) as cursor:
            assert await cursor.fetchone() == (1, 1)
    assert len(audio_service._buffer) == 0


@pytest.mark.asyncio
async def test_a_call_named_with_text_nothing_resolves_keeps_no_scientific_name(audio_service):
    miss = {"scientific_name": "Garden mystery bird", "common_name": None, "taxa_id": None, "is_not_found": True}
    with patch("app.services.taxonomy.taxonomy_service.taxonomy_service.get_names", new=AsyncMock(return_value=miss)):
        await audio_service.add_detection({"species": "Garden mystery bird", "confidence": 0.85, "sensor_id": "mic1"})

    assert audio_service._buffer[-1].scientific_name is None
