"""Settings backup export, envelope parsing, secret preservation, and import validation."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException

from app.auth import is_valid_auth_username, is_valid_bcrypt_hash
from app.config import Settings
from app.services.notification_links import public_base
from app.services.refill_mqtt import normalize_refill_topic, reserved_mqtt_topics
from app.services.second_opinion_policy import canonical_model_id, models_are_same, normalize_secondary_model_id
from app.utils.diagnostic_redaction import REDACTED_VALUE
from app.utils.integration_url import validated_http_base_url

CONFIG_BACKUP_FORMAT = "yawamf.config.backup"
CONFIG_BACKUP_FORMAT_VERSION = 1
MAX_CONFIG_BACKUP_BYTES = 2 * 1024 * 1024

AUTH_PASSWORD_REQUIRED_TO_ENABLE_MESSAGE = "Password is required when enabling authentication"

ALLOWED_INFERENCE_PROVIDERS = frozenset({"auto", "cpu", "cuda", "intel_gpu", "intel_cpu", "intel_npu"})
ALLOWED_NOTIFICATION_MODES = frozenset({"silent", "final", "standard", "realtime", "custom"})
ALLOWED_ENRICHMENT_MODES = frozenset({"single", "per_enrichment"})
ALLOWED_DATE_FORMATS = frozenset({"locale", "mdy", "dmy", "ymd"})
ALLOWED_TIME_FORMATS = frozenset({"locale", "12h", "24h"})

# Keys bound to one specific installation that must never leave a host or be
# overwritten by an imported backup.
INSTALLATION_BOUND_PATHS: tuple[tuple[str, ...], ...] = (
    ("auth", "session_secret"),
    ("auth", "oauth_token_secret"),
    ("auth", "session_version"),
    ("telemetry", "installation_id"),
    ("api_key",),
)

# Secret fields that are redacted when include_secrets=False and preserved on
# import when redacted or intentionally omitted.
BACKUP_SECRET_PATHS: tuple[tuple[str, ...], ...] = (
    ("frigate", "frigate_auth_token"),
    ("frigate", "mqtt_password"),
    ("birdweather", "station_token"),
    ("ha_weather", "access_token"),
    ("ebird", "api_key"),
    ("inaturalist", "client_id"),
    ("inaturalist", "client_secret"),
    ("llm", "api_key"),
    ("notifications", "discord", "webhook_url"),
    ("notifications", "pushover", "user_key"),
    ("notifications", "pushover", "api_token"),
    ("notifications", "telegram", "bot_token"),
    ("notifications", "telegram", "chat_id"),
    ("notifications", "email", "gmail_client_secret"),
    ("notifications", "email", "outlook_client_secret"),
    ("notifications", "email", "smtp_password"),
    ("auth", "password_hash"),
)

# Settings read only at application startup that require a container restart to
# take effect when changed by an import.
RESTART_REQUIRED_PATHS: tuple[tuple[str, ...], ...] = (
    ("system", "trusted_proxy_hosts"),
    ("system", "broadcaster_max_queue_size"),
    ("classification", "live_event_stale_drop_seconds"),
)


def _delete_nested_key(data: dict[str, Any], path: tuple[str, ...]) -> None:
    target: Any = data
    for segment in path[:-1]:
        if not isinstance(target, dict):
            return
        target = target.get(segment)
    if isinstance(target, dict):
        target.pop(path[-1], None)


def _redact_nested_key(data: dict[str, Any], path: tuple[str, ...]) -> None:
    target: Any = data
    for segment in path[:-1]:
        if not isinstance(target, dict):
            return
        target = target.get(segment)
    if isinstance(target, dict) and path[-1] in target:
        value = target[path[-1]]
        if isinstance(value, str) and value:
            target[path[-1]] = REDACTED_VALUE


def _get_nested_attr(obj: Any, path: tuple[str, ...]) -> Any:
    current = obj
    for segment in path:
        current = getattr(current, segment)
    return current


def _set_nested_attr(obj: Any, path: tuple[str, ...], value: Any) -> None:
    target = obj
    for segment in path[:-1]:
        target = getattr(target, segment)
    setattr(target, path[-1], value)


def build_config_backup_payload(
    current: Settings,
    *,
    config_path: Path,
    include_secrets: bool = True,
) -> dict[str, Any]:
    """Serialize persisted settings into a backup envelope, stripping host-bound keys."""
    dumped = current.model_dump(mode="json")
    for path in INSTALLATION_BOUND_PATHS:
        _delete_nested_key(dumped, path)
    if not include_secrets:
        for path in BACKUP_SECRET_PATHS:
            _redact_nested_key(dumped, path)

    return {
        "format": CONFIG_BACKUP_FORMAT,
        "format_version": CONFIG_BACKUP_FORMAT_VERSION,
        "app": "YA-WAMF",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "includes_secrets": bool(include_secrets),
        "config_path": str(config_path),
        "config": dumped,
    }


def extract_import_config(payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Validate backup envelope metadata and return a deep copy of the config dict plus includes_secrets."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid YA-WAMF config backup")

    is_envelope = any(key in payload for key in ("format", "format_version", "config"))
    if is_envelope:
        if "format" in payload and payload["format"] != CONFIG_BACKUP_FORMAT:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported backup format: expected '{CONFIG_BACKUP_FORMAT}'",
            )
        if "format_version" in payload:
            version = payload["format_version"]
            if (
                isinstance(version, bool)
                or not isinstance(version, int)
                or version < 1
                or version > CONFIG_BACKUP_FORMAT_VERSION
            ):
                raise HTTPException(
                    status_code=422,
                    detail=f"Unsupported backup format_version: {version!r}",
                )
        config = payload.get("config")
        if not isinstance(config, dict):
            raise HTTPException(status_code=422, detail="Invalid YA-WAMF config backup: missing config object")
        includes_secrets = payload.get("includes_secrets", True)
        if not isinstance(includes_secrets, bool):
            raise HTTPException(
                status_code=422,
                detail="Invalid YA-WAMF config backup: includes_secrets must be a boolean",
            )
        return copy.deepcopy(config), includes_secrets

    if "frigate" in payload and "classification" in payload:
        return copy.deepcopy(payload), True

    raise HTTPException(status_code=422, detail="Invalid YA-WAMF config backup")


def preserve_installation_and_redacted_secrets(
    imported: Settings,
    current: Settings,
    *,
    includes_secrets: bool,
) -> None:
    """Keep host-bound keys and preserve live secrets when the import carries redacted or omitted values."""
    imported.auth.session_secret = current.auth.session_secret
    imported.auth.oauth_token_secret = current.auth.oauth_token_secret
    imported.auth.session_version = current.auth.session_version
    imported.telemetry.installation_id = current.telemetry.installation_id
    imported.api_key = current.api_key

    for path in BACKUP_SECRET_PATHS:
        imported_value = _get_nested_attr(imported, path)
        if imported_value == REDACTED_VALUE or (not includes_secrets and imported_value in (None, "", REDACTED_VALUE)):
            _set_nested_attr(imported, path, _get_nested_attr(current, path))


def _validate_http_url_value(value: str, *, field_name: str, allow_empty: bool) -> str:
    stripped = value.strip().rstrip("/")
    if not stripped:
        if allow_empty:
            return ""
        raise HTTPException(status_code=422, detail=f"{field_name} must start with http:// or https://")
    if not public_base(stripped):
        raise HTTPException(status_code=422, detail=f"{field_name} must start with http:// or https://")
    try:
        parsed = urlsplit(stripped)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field_name} is not a valid URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(status_code=422, detail=f"{field_name} must start with http:// or https://")
    return stripped


def _clean_camera_audio_mapping(mapping: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for camera_name, mapping_value in (mapping or {}).items():
        if not isinstance(camera_name, str) or not isinstance(mapping_value, str):
            continue
        normalized_camera = camera_name.strip()
        if not normalized_camera:
            continue
        tokens = [token.strip() for token in re.split(r"[,\n;|]+", mapping_value) if token and token.strip()]
        if not tokens:
            continue
        cleaned[normalized_camera] = ", ".join(tokens)
    return cleaned


def _clean_camera_roles(roles: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for camera_name, role in (roles or {}).items():
        if not isinstance(camera_name, str) or not isinstance(role, str):
            continue
        normalized_camera = camera_name.strip()
        normalized_role = role.strip().lower()
        if not normalized_camera or normalized_role not in ("feeder", "nest"):
            continue
        if normalized_role == "feeder":
            continue
        cleaned[normalized_camera] = normalized_role
    return cleaned


def validate_and_normalize_imported_settings(
    imported: Settings,
    raw_config: dict[str, Any],
    *,
    requested_model_id: str,
    effective_active_model_id: str | None = None,
    is_retired_model_fn: Callable[[str | None], bool] | None = None,
    get_registry_model_meta_fn: Callable[[str], dict[str, Any] | None] | None = None,
) -> list[str]:
    """Validate imported settings against the same safety invariants as POST /api/settings.

    Raises HTTPException(422) on invalid input and returns non-fatal warnings.
    """
    warnings: list[str] = []

    # Auth lockout protection: always validate stored credentials and username so
    # an invalid hash cannot sneak in disabled and lock out the owner once enabled.
    if imported.auth.password_hash == "":
        imported.auth.password_hash = None
    if imported.auth.password_hash is not None and not is_valid_bcrypt_hash(imported.auth.password_hash):
        raise HTTPException(
            status_code=422,
            detail="Invalid auth.password_hash: authentication requires a valid bcrypt password hash",
        )
    if not is_valid_auth_username(imported.auth.username):
        raise HTTPException(
            status_code=422,
            detail="Username must contain only letters, numbers, underscore, hyphen, and period",
        )
    imported.auth.username = imported.auth.username.strip()

    if imported.auth.enabled and not imported.auth.password_hash:
        raise HTTPException(status_code=422, detail=AUTH_PASSWORD_REQUIRED_TO_ENABLE_MESSAGE)

    # URL validations matching SettingsUpdate / prepare_update.
    imported.frigate.frigate_url = _validate_http_url_value(
        imported.frigate.frigate_url,
        field_name="frigate.frigate_url",
        allow_empty=False,
    )
    imported.frigate.frigate_external_url = _validate_http_url_value(
        imported.frigate.frigate_external_url,
        field_name="frigate.frigate_external_url",
        allow_empty=True,
    )
    if imported.frigate.birdnet_url and imported.frigate.birdnet_url.strip():
        try:
            imported.frigate.birdnet_url = validated_http_base_url(
                imported.frigate.birdnet_url,
                integration_name="BirdNET-Go",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        imported.frigate.birdnet_url = ""
    imported.frigate.birdnet_external_url = _validate_http_url_value(
        imported.frigate.birdnet_external_url,
        field_name="frigate.birdnet_external_url",
        allow_empty=True,
    )

    if imported.notifications.instance_url is not None:
        normalized_instance = _validate_http_url_value(
            imported.notifications.instance_url,
            field_name="notifications.instance_url",
            allow_empty=True,
        )
        imported.notifications.instance_url = normalized_instance or None
    if imported.notifications.email.dashboard_url is not None:
        normalized_dashboard = _validate_http_url_value(
            imported.notifications.email.dashboard_url,
            field_name="notifications.email.dashboard_url",
            allow_empty=True,
        )
        imported.notifications.email.dashboard_url = normalized_dashboard or None

    # MQTT port and refill topic validation.
    mqtt_port = imported.frigate.mqtt_port
    if isinstance(mqtt_port, bool) or not isinstance(mqtt_port, int) or mqtt_port < 1 or mqtt_port > 65535:
        raise HTTPException(status_code=422, detail="frigate.mqtt_port must be between 1 and 65535")

    try:
        imported.frigate.refill_topic = normalize_refill_topic(
            imported.frigate.refill_topic,
            reserved=reserved_mqtt_topics(imported.frigate),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Classification numeric bounds and raw provider enum validation.
    raw_classification = raw_config.get("classification")
    if isinstance(raw_classification, dict) and "inference_provider" in raw_classification:
        raw_provider = raw_classification["inference_provider"]
        if not isinstance(raw_provider, str) or raw_provider.strip().lower() not in ALLOWED_INFERENCE_PROVIDERS:
            raise HTTPException(
                status_code=422,
                detail="classification.inference_provider must be one of: auto, cpu, cuda, intel_gpu, intel_cpu, intel_npu",
            )

    threshold = imported.classification.threshold
    if not math.isfinite(threshold) or threshold < 0.0 or threshold > 1.0:
        raise HTTPException(status_code=422, detail="classification.threshold must be between 0.0 and 1.0")
    min_confidence = imported.classification.min_confidence
    if not math.isfinite(min_confidence) or min_confidence < 0.0 or min_confidence > 1.0:
        raise HTTPException(status_code=422, detail="classification.min_confidence must be between 0.0 and 1.0")
    if imported.classification.video_classification_delay < 0:
        raise HTTPException(
            status_code=422,
            detail="classification.video_classification_delay must be 0 or greater",
        )
    if imported.classification.video_classification_max_retries < 0:
        raise HTTPException(
            status_code=422,
            detail="classification.video_classification_max_retries must be 0 or greater",
        )

    # Enum checks matching SettingsUpdate.
    notifications_mode = (imported.notifications.mode or "").strip().lower()
    if notifications_mode not in ALLOWED_NOTIFICATION_MODES:
        raise HTTPException(
            status_code=422,
            detail="notifications.mode must be one of: silent, final, standard, realtime, custom",
        )
    imported.notifications.mode = notifications_mode

    enrichment_mode = (imported.enrichment.mode or "").strip().lower()
    if enrichment_mode not in ALLOWED_ENRICHMENT_MODES:
        raise HTTPException(status_code=422, detail="enrichment.mode must be 'single' or 'per_enrichment'")
    imported.enrichment.mode = enrichment_mode

    date_format = (imported.date_format or "").strip().lower()
    if date_format not in ALLOWED_DATE_FORMATS:
        raise HTTPException(status_code=422, detail="date_format must be one of: locale, mdy, dmy, ymd")
    imported.date_format = date_format

    time_format = (imported.time_format or "").strip().lower()
    if time_format not in ALLOWED_TIME_FORMATS:
        raise HTTPException(status_code=422, detail="time_format must be one of: locale, 12h, 24h")
    imported.time_format = time_format

    # Garden camera / channel normalization and camera map cleanup.
    garden_cameras = set(imported.frigate.garden_cameras)
    imported.frigate.garden_motion_cameras = [
        camera for camera in imported.frigate.garden_motion_cameras if camera in garden_cameras
    ]
    imported.frigate.garden_notification_channels = list(dict.fromkeys(imported.frigate.garden_notification_channels))
    imported.frigate.camera_audio_mapping = _clean_camera_audio_mapping(imported.frigate.camera_audio_mapping)
    imported.frigate.camera_roles = _clean_camera_roles(imported.frigate.camera_roles)

    # Secondary model validation matching prepare_update.
    normalized_secondary = normalize_secondary_model_id(imported.classification.secondary_model_id)
    if normalized_secondary is not None:
        if is_retired_model_fn is None or get_registry_model_meta_fn is None:
            raise ValueError("Model registry lookup callbacks are required when validating secondary_model_id")

        canonical_lookup = canonical_model_id(normalized_secondary)
        if is_retired_model_fn(canonical_lookup):
            raise HTTPException(
                status_code=422,
                detail="That model has been retired and cannot be used for second opinions.",
            )
        model_meta = get_registry_model_meta_fn(canonical_lookup)
        if not model_meta or str(model_meta.get("artifact_kind") or "classifier") != "classifier":
            raise HTTPException(
                status_code=422,
                detail="Choose a supported bird identification model for second opinions.",
            )
        canonical_secondary = str(model_meta.get("id") or canonical_lookup).strip()
        if models_are_same(canonical_secondary, requested_model_id):
            raise HTTPException(
                status_code=422,
                detail="The second-opinion model must be different from your active identification model.",
            )
        if effective_active_model_id and models_are_same(canonical_secondary, effective_active_model_id):
            imported.classification.secondary_model_id = None
            warnings.append(
                f"Cleared second-opinion model '{canonical_secondary}' because it matches the active model on this host."
            )
        else:
            imported.classification.secondary_model_id = canonical_secondary
    else:
        imported.classification.secondary_model_id = None

    return warnings


def diff_restart_required_fields(previous: Settings, current: Settings) -> list[str]:
    """Return sorted dotted paths of startup-only settings that changed during import."""
    changed: list[str] = []
    for path in RESTART_REQUIRED_PATHS:
        if _get_nested_attr(previous, path) != _get_nested_attr(current, path):
            changed.append(".".join(path))
    return sorted(changed)
