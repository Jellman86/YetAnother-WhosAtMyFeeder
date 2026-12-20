"""Pure tests for capture diagnostic sanitization, bounding, timestamps, and step merging."""

from datetime import datetime, timedelta, timezone
import json

from app.models.capture_diagnostics import CaptureDiagnosticStep
from app.services.capture_diagnostics_sanitizer import (
    MAX_STEP_DATA_BYTES,
    REDACTED_PATH,
    format_utc_z,
    merge_diagnostic_steps,
    sanitize_diagnostic_payload,
    sanitize_diagnostic_text,
    serialize_bounded_step_data,
)
from app.utils.diagnostic_redaction import REDACTED_VALUE


def test_sanitize_text_redacts_secrets_urls_and_container_paths():
    raw = (
        "Failed fetching https://admin:s3cr3t@frigate.local:5000/api/events/1?token=tok123 "
        "using /data/models/bird.onnx and /config/config.json and /mnt/clips/a.mp4 "
        "and /app/app/main.py and /tmp/clip-123.mp4 (Authorization: Bearer eyJabc.def.ghi)"
    )
    cleaned = sanitize_diagnostic_text(raw, secrets=("super-secret-val",))

    assert "s3cr3t" not in cleaned
    assert "tok123" not in cleaned
    assert "eyJabc.def.ghi" not in cleaned
    assert "/data/models/bird.onnx" not in cleaned
    assert "/config/config.json" not in cleaned
    assert "/mnt/clips/a.mp4" not in cleaned
    assert "/app/app/main.py" not in cleaned
    assert "/tmp/clip-123.mp4" not in cleaned
    assert REDACTED_VALUE in cleaned
    assert REDACTED_PATH in cleaned


def test_sanitize_text_redacts_known_configured_secrets_and_file_urls():
    raw = "Error reading file:///data/speciesid.db with key my-custom-secret-999"
    cleaned = sanitize_diagnostic_text(raw, secrets=("my-custom-secret-999",))

    assert "my-custom-secret-999" not in cleaned
    assert "/data/speciesid.db" not in cleaned
    assert REDACTED_VALUE in cleaned
    assert REDACTED_PATH in cleaned


def test_sanitize_payload_recursively_redacts_sensitive_keys_and_paths():
    payload = {
        "camera": "feeder-1",
        "species_key": "erithacus rubecula",
        "authorization": "Bearer abc123",
        "x-api-key": "key-xyz",
        "nested": {
            "mqtt_password": "pw",
            "custom_token": "tok",
            "private_key": "pem-data",
            "clip_path": "/data/media/clips/123.mp4",
            "url": "https://user:pass@nvr.internal:8971/api/events/1",
            "items": ["/config/secrets.yaml", "ok-value", {"client_secret": "shh"}],
        },
        "non_finite": float("nan"),
    }

    cleaned = sanitize_diagnostic_payload(payload, secrets=("shh",))

    assert cleaned["camera"] == "feeder-1"
    assert cleaned["species_key"] == "erithacus rubecula"
    assert cleaned["authorization"] == REDACTED_VALUE
    assert cleaned["x-api-key"] == REDACTED_VALUE
    assert cleaned["nested"]["mqtt_password"] == REDACTED_VALUE
    assert cleaned["nested"]["custom_token"] == REDACTED_VALUE
    assert cleaned["nested"]["private_key"] == REDACTED_VALUE
    assert "/data/media/clips/123.mp4" not in cleaned["nested"]["clip_path"]
    assert REDACTED_PATH in cleaned["nested"]["clip_path"]
    assert "pass" not in cleaned["nested"]["url"]
    assert "user:" not in cleaned["nested"]["url"]
    assert "/config/secrets.yaml" not in cleaned["nested"]["items"][0]
    assert cleaned["nested"]["items"][1] == "ok-value"
    assert cleaned["nested"]["items"][2]["client_secret"] == REDACTED_VALUE
    assert cleaned["non_finite"] is None


def test_serialize_bounded_step_data_enforces_8kib_limit():
    oversized = {f"k{i}": "x" * 600 for i in range(40)}

    serialized = serialize_bounded_step_data(oversized)
    encoded = serialized.encode("utf-8")

    assert len(encoded) <= MAX_STEP_DATA_BYTES
    parsed = json.loads(serialized)
    assert isinstance(parsed, dict)
    assert parsed.get("_truncated") is True


def test_format_utc_z_normalizes_various_timestamps():
    assert format_utc_z(datetime(2026, 12, 20, 10, 5, 3)) == "2026-12-20T10:05:03Z"
    tz_plus2 = timezone(timedelta(hours=2))
    assert format_utc_z(datetime(2026, 12, 20, 12, 5, 3, tzinfo=tz_plus2)) == "2026-12-20T10:05:03Z"
    assert format_utc_z("2026-12-20 10:05:03.123456") == "2026-12-20T10:05:03.123456Z"
    assert format_utc_z("2026-12-20T10:05:03+00:00") == "2026-12-20T10:05:03Z"
    assert format_utc_z("2026-12-20T10:05:03Z") == "2026-12-20T10:05:03Z"


def test_merge_diagnostic_steps_returns_reconstructed_recorded_or_hybrid():
    rec_step = CaptureDiagnosticStep(
        id="trace:1",
        timestamp="2026-12-20T10:00:01Z",
        stage="classification",
        title="Classified snapshot",
        status="ok",
    )
    recon_same_stage = CaptureDiagnosticStep(
        id="reconstructed:classification",
        timestamp="2026-12-20T10:00:00Z",
        stage="classification",
        title="Snapshot classification",
        status="ok",
    )
    recon_other_stage = CaptureDiagnosticStep(
        id="reconstructed:video",
        timestamp="2026-12-20T10:00:05Z",
        stage="video",
        title="Video classification",
        status="ok",
    )

    source_only_recon, steps_only_recon = merge_diagnostic_steps([], [recon_other_stage, recon_same_stage])
    assert source_only_recon == "reconstructed"
    assert [s.id for s in steps_only_recon] == ["reconstructed:classification", "reconstructed:video"]

    source_only_rec, steps_only_rec = merge_diagnostic_steps([rec_step], [recon_same_stage])
    assert source_only_rec == "recorded"
    assert [s.id for s in steps_only_rec] == ["trace:1"]

    source_hybrid, steps_hybrid = merge_diagnostic_steps([rec_step], [recon_same_stage, recon_other_stage])
    assert source_hybrid == "hybrid"
    assert [s.id for s in steps_hybrid] == ["trace:1", "reconstructed:video"]
