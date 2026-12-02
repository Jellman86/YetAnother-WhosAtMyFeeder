"""Storage walks outlive individual HTTP requests without restarting on each poll."""

import asyncio

import pytest

from app.services import cache_stats_measurements
from app.services.cache_stats_measurements import CacheStatsMeasurements


@pytest.mark.asyncio
async def test_measurement_deadline_reports_failure_without_cancelling_the_shared_collection(monkeypatch):
    now = 0.0
    monkeypatch.setattr(cache_stats_measurements, "monotonic", lambda: now, raising=False)
    release = asyncio.Event()
    collecting = asyncio.Event()
    attempts = 0

    async def collect():
        nonlocal attempts
        attempts += 1
        collecting.set()
        await release.wait()
        return {"total_size_bytes": 123}

    measurements = CacheStatsMeasurements(collect)
    first = measurements.get()
    try:
        await asyncio.wait_for(collecting.wait(), 1)
        now += cache_stats_measurements.CACHE_STATS_MEASUREMENT_TIMEOUT_SECONDS
        expired = measurements.get(first["id"])
        assert expired["status"] == "failed"
        assert expired["completed_at"] is not None
        assert expired["stats"] is None

        second = measurements.get()
        assert second["id"] != first["id"]
        assert second["status"] == "running"
        release.set()
        await asyncio.sleep(0)
        result = measurements.get(second["id"])
        assert result["status"] == "completed"
        assert result["stats"] == {"total_size_bytes": 123}
        assert attempts == 1
        assert measurements.get(first["id"])["status"] == "failed"
    finally:
        release.set()
        await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("finish_offset", "status"),
    [(-1, "completed"), (1, "failed")],
)
async def test_result_is_determined_by_completion_time_regardless_of_when_client_polls(
    monkeypatch, finish_offset, status
):
    now = 0.0
    monkeypatch.setattr(cache_stats_measurements, "monotonic", lambda: now)
    release = asyncio.Event()

    async def collect():
        await release.wait()
        return {"total_size_bytes": 123}

    measurements = CacheStatsMeasurements(collect)
    first = measurements.get()
    await asyncio.sleep(0)
    now += cache_stats_measurements.CACHE_STATS_MEASUREMENT_TIMEOUT_SECONDS + finish_offset
    release.set()
    await asyncio.sleep(0)

    now += 2
    result = measurements.get(first["id"])
    assert result["status"] == status
    assert result["stats"] == ({"total_size_bytes": 123} if status == "completed" else None)


@pytest.mark.asyncio
async def test_pending_measurements_return_immediately_and_poll_one_shared_result():
    release = asyncio.Event()
    calls = 0

    async def collect():
        nonlocal calls
        calls += 1
        await release.wait()
        return {"total_size_bytes": 123}

    measurements = CacheStatsMeasurements(collect)
    first = measurements.get()
    assert first["status"] == "running"
    assert first["stats"] is None
    await asyncio.sleep(0)
    assert measurements.get()["id"] == first["id"]
    assert measurements.get(first["id"])["status"] == "running"
    assert calls == 1
    release.set()
    await asyncio.sleep(0)
    result = measurements.get(first["id"])
    assert result["status"] == "completed"
    assert result["stats"] == {"total_size_bytes": 123}
    assert measurements.get(first["id"])["stats"] == result["stats"]
    assert calls == 1


@pytest.mark.asyncio
async def test_a_new_measurement_does_not_discard_another_clients_completed_result():
    async def collect():
        return {"total_size_bytes": 12}

    measurements = CacheStatsMeasurements(collect)
    first = measurements.get()
    await asyncio.sleep(0)
    second = measurements.get()
    assert second["id"] != first["id"]
    assert measurements.get(first["id"])["status"] == "completed"
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_failed_measurement_hides_internal_details_and_allows_retry():
    async def collect():
        raise OSError("private-storage-details")

    measurements = CacheStatsMeasurements(collect)
    first = measurements.get()
    await asyncio.sleep(0)
    result = measurements.get(first["id"])
    assert result["status"] == "failed"
    assert "private-storage-details" not in str(result)
    assert result["stats"] is None
    assert measurements.get()["id"] != first["id"]
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_retained_results_are_bounded_and_unknown_ids_do_not_start_work():
    calls = 0

    async def collect():
        nonlocal calls
        calls += 1
        return {"total_size_bytes": calls}

    measurements = CacheStatsMeasurements(collect, max_retained=2)
    first = measurements.get()
    await asyncio.sleep(0)
    second = measurements.get()
    await asyncio.sleep(0)
    third = measurements.get()
    await asyncio.sleep(0)
    with pytest.raises(KeyError):
        measurements.get(first["id"])
    assert measurements.get(second["id"])["status"] == "completed"
    assert measurements.get(third["id"])["status"] == "completed"
    assert calls == 3
