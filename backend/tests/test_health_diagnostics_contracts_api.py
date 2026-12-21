"""API contract tests for /api/diagnostics/captures/recent, /health, and /snapshot."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from unittest.mock import AsyncMock
import uuid

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import close_db, get_db, init_db
from app.main import app
from app.models.garden import GardenAutomaticCheck, GardenPresenceMass, InferenceExecution
from app.repositories.detection_repository import Detection, DetectionRepository
from app.repositories.garden_repository import GardenRepository
from app.services import service_connections
from app.services.capture_diagnostics_sanitizer import REDACTED_PATH
from app.services.capture_diagnostics_service import capture_diagnostics_service
from app.services.error_diagnostics import error_diagnostics_history
from app.services.mqtt_service import mqtt_service
from app.utils.diagnostic_redaction import REDACTED_VALUE


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture(autouse=True)
async def isolated_db():
    await init_db()
    yield
    async with get_db() as db:
        for table in (
            "capture_diagnostic_traces",
            "garden_owner_identifications",
            "garden_domestic_routes",
            "garden_saved_crops",
            "garden_kept_media",
            "garden_automatic_checks",
            "garden_identifications",
            "garden_motion_sources",
            "garden_motion_cursors",
            "garden_captures",
            "snapshot_candidates",
            "audio_detections",
            "detections",
        ):
            await db.execute(f"DELETE FROM {table}")
        await db.commit()
    await close_db()


@pytest.fixture(autouse=True)
def reset_settings_and_state():
    orig_auth = settings.auth.enabled
    orig_public = settings.public_access.enabled
    orig_mqtt_pw = settings.frigate.mqtt_password
    orig_warnings = list(getattr(app.state, "startup_warnings", []) or [])
    error_diagnostics_history.clear()
    app.state.startup_warnings = []
    yield
    error_diagnostics_history.clear()
    app.state.startup_warnings = orig_warnings
    settings.auth.enabled = orig_auth
    settings.public_access.enabled = orig_public
    settings.frigate.mqtt_password = orig_mqtt_pw


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _seed_bird(
    event_id: str,
    *,
    detection_time: datetime,
    camera: str = "feeder-north",
    display_name: str = "European Robin",
    category_name: str = "Erithacus rubecula",
    scientific_name: str | None = "Erithacus rubecula",
    score: float = 0.91,
    is_hidden: bool = False,
    manual_tagged: bool = False,
    video_status: str | None = None,
    video_error: str | None = None,
    video_blocked: bool = False,
) -> None:
    async with get_db() as db:
        repo = DetectionRepository(db)
        await repo.create(
            Detection(
                detection_time=detection_time,
                detection_index=1,
                score=score,
                display_name=display_name,
                category_name=category_name,
                frigate_event=event_id,
                camera_name=camera,
                scientific_name=scientific_name,
                common_name=display_name,
                is_hidden=is_hidden,
                manual_tagged=manual_tagged,
            )
        )
        if video_status is not None or video_error is not None or video_blocked:
            await db.execute(
                """
                UPDATE detections
                SET video_classification_status = ?,
                    video_classification_error = ?,
                    video_result_blocked = ?
                WHERE frigate_event = ?
                """,
                (video_status, video_error, 1 if video_blocked else 0, event_id),
            )
            await db.commit()


async def _seed_garden(
    *,
    observed_at: str,
    camera: str = "patio",
    label: str = "fox",
    frigate_event: str | None = None,
    decision_reason: str | None = None,
    auto_outcome: str | None = None,
    fallback_reason: str | None = None,
    blocked: bool = False,
) -> str:
    ev_id = frigate_event or f"garden-ev-{uuid.uuid4().hex[:10]}"
    async with get_db() as db:
        repo = GardenRepository(db)
        assert await repo.capture(ev_id, camera, label, observed_at, True) is True
        capture = await repo.find_by_frigate_event(ev_id)
        assert capture is not None
        capture_id = capture.id

        if decision_reason is not None or auto_outcome is not None or fallback_reason is not None:
            outcome = auto_outcome or "animal"
            img_sha = _sha256(f"img-{capture_id}".encode())
            if outcome == "unavailable":
                check = GardenAutomaticCheck(
                    outcome="unavailable",
                    checked_at=observed_at,
                    policy_version=2,
                    decision_reason=decision_reason,
                )
            else:
                execution = (
                    InferenceExecution(
                        model_id="garden-speciesnet-4.0.3a",
                        provider="cpu",
                        requested_provider="intel_npu",
                        devices=["CPU"],
                        checked_at=observed_at,
                        fallback_reason=fallback_reason,
                    )
                    if fallback_reason is not None
                    else None
                )
                check = GardenAutomaticCheck(
                    outcome=outcome,  # type: ignore[arg-type]
                    checked_at=observed_at,
                    policy_version=2,
                    decision_reason=decision_reason,
                    naming_score=0.72,
                    naming_threshold=0.85,
                    execution=execution,
                    image_sha256=img_sha,
                    variant="4.0.3a",
                    model_sha256=_sha256(b"m"),
                    package_sha256=_sha256(b"p"),
                    mass=GardenPresenceMass(bird=0.05, animal=0.85, human=0.0, non_animal=0.05, other=0.05),
                    box_xywh=(0.2, 0.2, 0.04, 0.04),
                    devices=["CPU"],
                )
            await repo.save_automatic_check(capture, check)

        if blocked:
            await repo.block_capture(capture_id)
        return capture_id


@pytest.mark.asyncio
async def test_new_diagnostics_contracts_require_owner_auth(client: httpx.AsyncClient):
    endpoints = (
        "/api/diagnostics/captures/recent",
        "/api/diagnostics/health",
        "/api/diagnostics/snapshot",
    )

    settings.auth.enabled = True
    settings.public_access.enabled = False
    for path in endpoints:
        resp = await client.get(path)
        assert resp.status_code == 401, f"{path} should require auth when enabled"

    settings.public_access.enabled = True
    for path in endpoints:
        resp = await client.get(path)
        assert resp.status_code == 403, f"{path} should forbid guest access"


@pytest.mark.asyncio
async def test_recent_captures_filters_ordering_enrichment_and_exclusions(client: httpx.AsyncClient, monkeypatch):
    settings.auth.enabled = False
    settings.public_access.enabled = False

    # Prove zero filesystem/media checks or full report reconstruction are performed.
    def _forbid(*_args, **_kwargs):
        raise AssertionError("Recent captures listing must not probe media cache or archive")

    monkeypatch.setattr("app.services.capture_diagnostics_service.media_cache.has_snapshot", _forbid)
    monkeypatch.setattr("app.services.capture_diagnostics_service.archive_service.snapshot_path", _forbid)

    t_same = datetime(2026, 12, 20, 15, 0, 0)
    t_older = datetime(2026, 12, 20, 14, 0, 0)
    t_newest = datetime(2026, 12, 20, 16, 0, 0)

    # Seed birds:
    # 1. Hidden bird with video failure (no recorded traces -> zero-trace capture still listed!)
    await _seed_bird(
        "bird-hidden-fail",
        detection_time=t_newest,
        is_hidden=True,
        video_status="failed",
        video_error="Failed decoding /data/clips/secret.mp4",
    )
    # 2. Two birds at identical timestamp to test deterministic capture_id DESC tie-break
    await _seed_bird("bird-tie-a", detection_time=t_same, manual_tagged=True)
    await _seed_bird("bird-tie-z", detection_time=t_same, video_blocked=True)
    # 3. Older bird with recorded fallback trace
    await _seed_bird("bird-traced", detection_time=t_older)
    await capture_diagnostics_service.record_steps(
        "bird",
        "bird-traced",
        [
            {"stage": "frigate", "status": "ok", "title": "Received", "recorded_at": "2026-12-20T14:00:01Z"},
            {
                "stage": "media",
                "status": "fallback",
                "title": "Snapshot fallback",
                "recorded_at": "2026-12-20T14:00:05Z",
            },
        ],
    )

    # Seed Garden captures:
    # 1. Garden at exact same timestamp as bird-tie-* -> must sort AFTER birds at same timestamp (bird < garden ASC)
    #    Routine policy hold (crop_too_small + veto trace) must NOT mark has_issues=True.
    garden_tie_id = await _seed_garden(
        observed_at="2026-12-20T15:00:00Z",
        decision_reason="crop_too_small",
    )
    await capture_diagnostics_service.record_step(
        "garden",
        garden_tie_id,
        stage="crop",
        status="veto",
        title="Garden input crop checked",
        recorded_at="2026-12-20T15:00:01Z",
    )
    # 2. Garden dismissed below confidence threshold -> routine background noise, must NOT mark has_issues=True.
    garden_below_id = await _seed_garden(
        observed_at="2026-12-20T14:45:00Z",
        auto_outcome="uncertain",
        decision_reason="below_threshold",
    )
    # 3. Garden with accelerator fallback (no traces) -> real degraded execution, MUST mark has_issues=True.
    garden_fallback_id = await _seed_garden(
        observed_at="2026-12-20T14:35:00Z",
        auto_outcome="uncertain",
        decision_reason="below_threshold",
        fallback_reason="accelerator_unavailable",
    )
    # 4. Garden with automatic check unavailable (no traces) -> real failure, MUST mark has_issues=True.
    garden_unavail_id = await _seed_garden(
        observed_at="2026-12-20T14:30:00Z",
        auto_outcome="unavailable",
    )
    # 5. Blocked Garden capture (MUST be excluded)
    blocked_id = await _seed_garden(
        observed_at="2026-12-20T16:30:00Z",
        blocked=True,
    )

    # Seed orphan traces for non-existent bird and garden captures (MUST be excluded)
    await capture_diagnostics_service.record_step(
        "bird", "orphan-bird-999", stage="frigate", status="error", title="Orphan bird"
    )
    await capture_diagnostics_service.record_step(
        "garden", "orphan-garden-999", stage="trigger", status="error", title="Orphan garden"
    )

    # Combined list
    resp = await client.get("/api/diagnostics/captures/recent")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "private, no-store"
    body = resp.json()
    assert body["generated_at"].endswith("Z")

    items = body["items"]
    ids = [(item["capture_kind"], item["capture_id"]) for item in items]
    assert ids == [
        ("bird", "bird-hidden-fail"),
        ("bird", "bird-tie-z"),
        ("bird", "bird-tie-a"),
        ("garden", garden_tie_id),
        ("garden", garden_below_id),
        ("garden", garden_fallback_id),
        ("garden", garden_unavail_id),
        ("bird", "bird-traced"),
    ]
    assert blocked_id not in [item["capture_id"] for item in items]
    assert "orphan-bird-999" not in [item["capture_id"] for item in items]
    assert "orphan-garden-999" not in [item["capture_id"] for item in items]

    by_id = {item["capture_id"]: item for item in items}

    # Hidden bird included with outcome="hidden", zero recorded steps, has_issues=True, path sanitized
    hidden = by_id["bird-hidden-fail"]
    assert hidden["outcome"] == "hidden"
    assert hidden["has_recorded_steps"] is False
    assert hidden["recorded_steps_count"] == 0
    assert hidden["last_recorded_at"] is None
    assert hidden["has_issues"] is True
    assert "/data/clips/secret.mp4" not in (hidden["decision_reason"] or "")
    assert REDACTED_PATH in (hidden["decision_reason"] or "")

    # Owner species rejection (video_result_blocked) is an owner decision, not an error/fallback
    assert by_id["bird-tie-z"]["has_issues"] is False
    assert by_id["bird-tie-z"]["decision_reason"] == "video_result_blocked"
    assert by_id["bird-tie-a"]["outcome"] == "manual_confirmed"
    assert by_id["bird-tie-a"]["has_issues"] is False

    # Recorded trace enrichment (fallback step counts as an issue)
    traced = by_id["bird-traced"]
    assert traced["has_recorded_steps"] is True
    assert traced["recorded_steps_count"] == 2
    assert traced["has_issues"] is True
    assert traced["last_recorded_at"] == "2026-12-20T14:00:05Z"

    # Garden issue flags: policy holds / low-confidence filtering are NOT issues;
    # only real failures (unavailable) and fallbacks (accelerator_unavailable) set has_issues=True.
    assert by_id[garden_tie_id]["has_issues"] is False
    assert by_id[garden_tie_id]["decision_reason"] == "crop_too_small"
    assert by_id[garden_below_id]["has_issues"] is False
    assert by_id[garden_below_id]["decision_reason"] == "below_threshold"
    assert by_id[garden_fallback_id]["has_issues"] is True
    assert by_id[garden_unavail_id]["has_issues"] is True

    # Kind filtering
    bird_only = (await client.get("/api/diagnostics/captures/recent", params={"kind": "bird"})).json()
    assert all(item["capture_kind"] == "bird" for item in bird_only["items"])
    assert len(bird_only["items"]) == 4

    garden_only = (await client.get("/api/diagnostics/captures/recent", params={"kind": "garden"})).json()
    assert all(item["capture_kind"] == "garden" for item in garden_only["items"])
    assert len(garden_only["items"]) == 4

    # Limit enforcement & clamping validation
    limited = (await client.get("/api/diagnostics/captures/recent", params={"limit": 2})).json()
    assert len(limited["items"]) == 2
    assert [item["capture_id"] for item in limited["items"]] == ["bird-hidden-fail", "bird-tie-z"]
    assert (await client.get("/api/diagnostics/captures/recent", params={"limit": 0})).status_code == 422
    assert (await client.get("/api/diagnostics/captures/recent", params={"limit": 101})).status_code == 422


@pytest.mark.asyncio
async def test_diagnostics_health_returns_live_measured_problems_only(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.mqtt_password = "live-secret-password"

    # Record a historical error in error_diagnostics_history — MUST NOT become a measured problem!
    error_diagnostics_history.record(
        source="event_pipeline",
        component="event_processor",
        reason_code="historical_only_exception",
        message="Old historical failure",
        severity="critical",
    )

    now = datetime.now(timezone.utc)
    mqtt_service.connection.failed(now, "Failed auth with live-secret-password on /config/mosquitto.conf")
    service_connections.frigate_reachability.record_failure("timeout", now)
    app.state.startup_warnings = [{"phase": "models", "error": "Missing /data/models/missing.onnx"}]

    resp = await client.get("/api/diagnostics/health")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "private, no-store"
    body = resp.json()

    assert body["generated_at"].endswith("Z")
    assert isinstance(body["health"], dict)
    assert body["connections"]["mqtt"]["state"] == "disconnected"
    assert body["connections"]["frigate"]["state"] == "unreachable"

    problem_ids = {p["id"] for p in body["measured_problems"]}
    assert "mqtt_disconnected" in problem_ids
    assert "frigate_unreachable" in problem_ids
    assert "startup_warning_0" in problem_ids
    assert not any("historical" in p["id"] or "historical" in p["summary"].lower() for p in body["measured_problems"])

    serialized = json.dumps(body)
    assert "live-secret-password" not in serialized
    assert "/config/mosquitto.conf" not in serialized
    assert "/data/models/missing.onnx" not in serialized


@pytest.mark.asyncio
async def test_diagnostics_snapshot_sanitizes_includes_telemetry_and_skips_video_probe(
    client: httpx.AsyncClient, monkeypatch
):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    settings.frigate.mqtt_password = "snapshot-secret-token"

    video_probe = AsyncMock(side_effect=AssertionError("Snapshot must never invoke collect_video_sample_diagnostic"))
    monkeypatch.setattr("app.routers.diagnostics.collect_video_sample_diagnostic", video_probe)

    # Seed 25 birds to confirm snapshot caps recent_captures to 20.
    base = datetime(2026, 12, 20, 12, 0, 0)
    for idx in range(25):
        await _seed_bird(f"snap-bird-{idx:02d}", detection_time=base + timedelta(minutes=idx))

    app.state.startup_warnings = [
        {"phase": "cache", "error": "Cannot read /data/secret/file with snapshot-secret-token"}
    ]

    resp = await client.get("/api/diagnostics/snapshot")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "private, no-store"
    assert video_probe.await_count == 0

    body = resp.json()
    assert body["schema_version"] == "2026-12-20.system-support-snapshot.v1"
    assert body["generated_at"].endswith("Z")
    assert isinstance(body["app_version"], str) and body["app_version"]
    assert isinstance(body["health"], dict)
    assert isinstance(body["connections"], dict)
    assert isinstance(body["measured_problems"], list)
    assert body["system_telemetry"] is not None
    assert "drm_diagnostics" in body["system_telemetry"]
    assert "host" in body["system_telemetry"]
    assert len(body["recent_captures"]) == 20
    assert body["recent_captures"][0]["capture_id"] == "snap-bird-24"

    # No incident workspace sprawl
    assert "backend_diagnostics" not in body
    assert "focused_diagnostics" not in body

    serialized = json.dumps(body)
    assert "snapshot-secret-token" not in serialized
    assert "/data/secret/file" not in serialized
    assert REDACTED_VALUE in serialized
    assert REDACTED_PATH in serialized


@pytest.mark.asyncio
async def test_recent_captures_handles_missing_trace_table_gracefully(client: httpx.AsyncClient):
    settings.auth.enabled = False
    settings.public_access.enabled = False
    await _seed_bird("bird-no-trace-table", detection_time=datetime(2026, 12, 20, 17, 0, 0))

    async with get_db() as db:
        await db.execute("DROP TABLE IF EXISTS capture_diagnostic_traces")
        await db.commit()

    try:
        resp = await client.get("/api/diagnostics/captures/recent")
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["capture_id"] == "bird-no-trace-table"
        assert items[0]["has_recorded_steps"] is False
        assert items[0]["recorded_steps_count"] == 0
    finally:
        # Restore table so isolated_db teardown succeeds cleanly.
        async with get_db() as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS capture_diagnostic_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    capture_kind TEXT NOT NULL CHECK(capture_kind IN ('bird', 'garden')),
                    capture_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT,
                    duration_ms REAL,
                    data_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            await db.commit()
