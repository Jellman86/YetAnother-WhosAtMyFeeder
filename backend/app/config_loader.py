import json
import os
import secrets as secrets_lib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import structlog
from pydantic import ValidationError

from .utils.private_files import write_private_text

from .config_models import (
    AuthSettings,
    AccessibilitySettings,
    AppearanceSettings,
    BirdWeatherSettings,
    BUNDLED_CLASSIFIER_FILE,
    HomeAssistantWeatherSettings,
    ClassificationSettings,
    DEFAULT_AI_ANALYSIS_PROMPT,
    DEFAULT_AI_CONVERSATION_PROMPT,
    DEFAULT_AI_CHART_PROMPT,
    DEFAULT_LLM_MODEL,
    DEFAULT_WORKER_HARD_DEADLINE_SECONDS,
    DEFAULT_TRUSTED_PROXY_HOSTS,
    EbirdSettings,
    EnrichmentSettings,
    FrigateSettings,
    InaturalistSettings,
    LEGACY_DEFAULT_AI_ANALYSIS_PROMPT,
    LEGACY_DEFAULT_AI_CONVERSATION_PROMPT,
    LLMSettings,
    LocationSettings,
    MaintenanceSettings,
    MediaCacheSettings,
    NotificationSettings,
    PublicAccessSettings,
    SystemSettings,
    TELEMETRY_SERVICE,
    TelemetrySettings,
    VisitSettings,
    telemetry_service_url,
    _expand_trusted_hosts,
)

log = structlog.get_logger()


def _persist_generated_auth_secret(config_path: Path, secret_key: str, secret_value: str) -> bool:
    try:
        data: dict[str, Any] = {}
        if config_path.exists():
            data = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}

        auth = data.get("auth")
        if not isinstance(auth, dict):
            auth = {}
        if auth.get(secret_key):
            return True

        auth[secret_key] = secret_value
        data["auth"] = auth

        write_private_text(config_path, json.dumps(data, indent=2))
        return True
    except Exception as e:
        log.warning("Failed to persist generated auth secret", path=str(config_path), key=secret_key, error=str(e))
        return False


LEGACY_MEDIA_SWITCH_ENV: dict[str, str] = {
    "enabled": "MEDIA_CACHE__ENABLED",
    "cache_snapshots": "MEDIA_CACHE__CACHE_SNAPSHOTS",
}


def _legacy_switch_on(value: Any) -> bool:
    return value is not False and str(value).strip().lower() != "false"


def migrate_imported_media_controls(config: dict[str, Any], *, origin: str = "the restored backup") -> None:
    """Apply the same one-time media migration to a restored backup (#622).

    A backup taken before the upgrade carries the removed switches and no marker; restored as it
    stands it would turn back on what the startup migration turned off.
    """
    media = config.get("media_cache")
    if not isinstance(media, dict):
        return
    if "frigate" not in config:
        frigate: dict[str, Any] = {}
        config["frigate"] = frigate
    else:
        frigate = config["frigate"]
        if not isinstance(frigate, dict):
            return
    legacy = {key: _legacy_switch_on(media.pop(key)) for key in list(LEGACY_MEDIA_SWITCH_ENV) if key in media}
    _migrate_media_storage_controls(media, frigate, legacy, origin=origin)


RETIRED_MEDIA_SWITCH_HINT = (
    "Saving settings once removes them from config.json; delete any of the environment variables from your "
    "compose file."
)


def _retired_media_switches_found(legacy: dict[str, bool], origin: str) -> list[str]:
    """Where each retired switch was set, so the warning says what to remove and where."""
    found = []
    for key in sorted(legacy):
        env_key = LEGACY_MEDIA_SWITCH_ENV[key]
        found.append(env_key if env_key in os.environ else f"media_cache.{key} in {origin}")
    return found


def _migrate_media_storage_controls(
    media_cache_data: dict[str, Any], frigate_data: dict[str, Any], legacy: dict[str, bool], origin: str = "config.json"
) -> None:
    """Retire the "Media Cache" and "Snapshots" switches without a jump in disk use (#622).

    Photographs and visit media are now always kept. An install that had a switch off was storing
    almost nothing, while its high-quality setting, and with the cache off its full-visit clips,
    did nothing visible. Turned on silently they would cost about 4 MB and 25 MB a visit. So they
    are turned off once, which changes nothing the owner could see, and the marker keeps any
    later choice. An explicit environment variable is never overridden.
    """
    if media_cache_data.get("storage_controls_migrated"):
        if legacy:
            log.warning(
                "Retired media switches are still set and are ignored: photographs and visit media are always kept now",
                found=_retired_media_switches_found(legacy, origin),
                hint=RETIRED_MEDIA_SWITCH_HINT,
            )
        return
    cache_off = legacy.get("enabled") is False
    photos_off = legacy.get("cache_snapshots") is False
    changed: list[str] = []
    if (cache_off or photos_off) and "MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOTS" not in os.environ:
        if media_cache_data.get("high_quality_event_snapshots"):
            changed.append("media_cache.high_quality_event_snapshots")
        media_cache_data["high_quality_event_snapshots"] = False
    if cache_off and "FRIGATE__RECORDING_CLIP_ENABLED" not in os.environ:
        if frigate_data.get("recording_clip_enabled"):
            changed.append("frigate.recording_clip_enabled")
        frigate_data["recording_clip_enabled"] = False
    media_cache_data["storage_controls_migrated"] = True
    if legacy:
        log.warning(
            "Retired media switches migrated: photographs and visit media are always kept now",
            found=_retired_media_switches_found(legacy, origin),
            turned_off=changed,
            hint=RETIRED_MEDIA_SWITCH_HINT,
        )


CLASSIFICATION_ENV_OVERRIDES: dict[str, tuple[str, ...]] = {
    "write_frigate_sublabel": ("CLASSIFICATION__WRITE_FRIGATE_SUBLABEL",),
    "personalized_rerank_enabled": ("CLASSIFICATION__PERSONALIZED_RERANK_ENABLED",),
    "auto_video_classification": ("CLASSIFICATION__AUTO_VIDEO_CLASSIFICATION",),
    "video_classification_delay": ("CLASSIFICATION__VIDEO_CLASSIFICATION_DELAY",),
    "video_classification_max_retries": ("CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_RETRIES",),
    "video_classification_retry_interval": ("CLASSIFICATION__VIDEO_CLASSIFICATION_RETRY_INTERVAL",),
    "video_classification_max_concurrent": ("CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_CONCURRENT",),
    "video_classification_failure_threshold": ("CLASSIFICATION__VIDEO_FAILURE_THRESHOLD",),
    "video_classification_failure_window_minutes": ("CLASSIFICATION__VIDEO_FAILURE_WINDOW_MINUTES",),
    "video_classification_failure_cooldown_minutes": ("CLASSIFICATION__VIDEO_FAILURE_COOLDOWN_MINUTES",),
    "video_classification_timeout_seconds": ("CLASSIFICATION__VIDEO_CLASSIFICATION_TIMEOUT_SECONDS",),
    "video_classification_stale_minutes": ("CLASSIFICATION__VIDEO_CLASSIFICATION_STALE_MINUTES",),
    "video_classification_frames": ("CLASSIFICATION__VIDEO_CLASSIFICATION_FRAMES",),
    "strict_non_finite_output": ("CLASSIFICATION__STRICT_NON_FINITE_OUTPUT", "CLASSIFIER_STRICT_NON_FINITE_OUTPUT"),
    "inference_provider": ("CLASSIFICATION__INFERENCE_PROVIDER", "CLASSIFICATION__USE_CUDA"),
    "secondary_model_id": ("CLASSIFICATION__SECONDARY_MODEL_ID",),
    "secondary_model_idle_unload_seconds": ("CLASSIFICATION__SECONDARY_MODEL_IDLE_UNLOAD_SECONDS",),
    "image_execution_mode": ("CLASSIFICATION__IMAGE_EXECUTION_MODE",),
    "live_worker_count": ("CLASSIFICATION__LIVE_WORKER_COUNT",),
    "background_worker_count": ("CLASSIFICATION__BACKGROUND_WORKER_COUNT",),
    "worker_heartbeat_timeout_seconds": ("CLASSIFICATION__WORKER_HEARTBEAT_TIMEOUT_SECONDS",),
    "video_worker_heartbeat_timeout_seconds": ("CLASSIFICATION__VIDEO_WORKER_HEARTBEAT_TIMEOUT_SECONDS",),
    "worker_hard_deadline_seconds": ("CLASSIFICATION__WORKER_HARD_DEADLINE_SECONDS",),
    "background_worker_hard_deadline_seconds": ("CLASSIFICATION__BACKGROUND_WORKER_HARD_DEADLINE_SECONDS",),
    "worker_ready_timeout_seconds": ("CLASSIFICATION__WORKER_READY_TIMEOUT_SECONDS",),
    "worker_restart_window_seconds": ("CLASSIFICATION__WORKER_RESTART_WINDOW_SECONDS",),
    "worker_restart_threshold": ("CLASSIFICATION__WORKER_RESTART_THRESHOLD",),
    "worker_breaker_cooldown_seconds": ("CLASSIFICATION__WORKER_BREAKER_COOLDOWN_SECONDS",),
    "live_event_stale_drop_seconds": ("CLASSIFICATION__LIVE_EVENT_STALE_DROP_SECONDS",),
    "live_event_coalescing_enabled": ("CLASSIFICATION__LIVE_EVENT_COALESCING_ENABLED",),
    "ai_pricing_json": ("CLASSIFICATION__AI_PRICING_JSON",),
    "max_classification_results": ("CLASSIFICATION__MAX_CLASSIFICATION_RESULTS",),
}


def _optional_int(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    return int(raw)


def _parse_string_list_env(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


def _visit_settings(data: dict[str, Any]) -> VisitSettings:
    # A mistyped gap must not stop the feeder recording: group by the default and say why.
    try:
        return VisitSettings(**data)
    except ValidationError as error:
        log.warning("visit_gap_invalid_using_default", error=str(error), default=VisitSettings().gap_seconds)
        return VisitSettings()


def _parse_secondary_model_idle_unload_seconds(raw: Any, *, source: str) -> int:
    """Parse secondary_model_idle_unload_seconds defensively so a mistyped value never blocks boot."""
    default = 90
    if isinstance(raw, bool):
        log.warning(
            "secondary_model_idle_unload_invalid_using_default",
            source=source,
            value=raw,
            default=default,
        )
        return default
    if isinstance(raw, float):
        if not raw.is_integer():
            log.warning(
                "secondary_model_idle_unload_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
        parsed = int(raw)
    elif isinstance(raw, int):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            log.warning(
                "secondary_model_idle_unload_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
        try:
            parsed = int(text)
        except ValueError:
            log.warning(
                "secondary_model_idle_unload_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
    else:
        log.warning(
            "secondary_model_idle_unload_invalid_using_default",
            source=source,
            value=raw,
            default=default,
        )
        return default

    if parsed < -1 or parsed > 86400:
        log.warning(
            "secondary_model_idle_unload_out_of_range_using_default",
            source=source,
            value=parsed,
            default=default,
        )
        return default
    return parsed


def _parse_camera_offline_bool(raw: Any, *, field: str, default: bool, source: str) -> bool:
    """Parse a camera offline boolean setting defensively so a mistyped value never blocks boot."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in {"true", "1"}:
            return True
        if normalized in {"false", "0"}:
            return False
    log.warning(
        "camera_offline_bool_invalid_using_default",
        field=field,
        source=source,
        value=raw,
        default=default,
    )
    return default


def _parse_camera_offline_grace_seconds(raw: Any, *, source: str) -> int:
    """Parse camera_offline_grace_seconds defensively so a mistyped value never blocks boot."""
    default = 120
    if isinstance(raw, bool):
        log.warning(
            "camera_offline_grace_seconds_invalid_using_default",
            source=source,
            value=raw,
            default=default,
        )
        return default
    if isinstance(raw, float):
        if not raw.is_integer():
            log.warning(
                "camera_offline_grace_seconds_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
        parsed = int(raw)
    elif isinstance(raw, int):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            log.warning(
                "camera_offline_grace_seconds_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
        try:
            parsed = int(text)
        except ValueError:
            log.warning(
                "camera_offline_grace_seconds_invalid_using_default",
                source=source,
                value=raw,
                default=default,
            )
            return default
    else:
        log.warning(
            "camera_offline_grace_seconds_invalid_using_default",
            source=source,
            value=raw,
            default=default,
        )
        return default

    if parsed < 30 or parsed > 3600:
        log.warning(
            "camera_offline_grace_seconds_out_of_range_using_default",
            source=source,
            value=parsed,
            default=default,
        )
        return default
    return parsed


def _classification_overridden_by_env(key: str) -> bool:
    env_keys = CLASSIFICATION_ENV_OVERRIDES.get(key, ())
    return any(env_key in os.environ for env_key in env_keys)


def _infer_notification_species_mode(filters: Any) -> str:
    if not isinstance(filters, dict):
        return "none"

    raw_mode = str(filters.get("species_mode") or "").strip().lower()
    if raw_mode in {"none", "blacklist", "whitelist"}:
        return raw_mode

    if filters.get("species_blacklist_structured"):
        return "blacklist"
    if filters.get("species_whitelist_structured") or filters.get("species_whitelist"):
        return "whitelist"
    return "none"


def _legacy_config_implies_completed_setup(file_data: Any) -> bool:
    if not isinstance(file_data, dict):
        return False

    auth = file_data.get("auth")
    if isinstance(auth, dict):
        if auth.get("password_hash"):
            return True
        if "enabled" in auth:
            return True

    # Fresh containers may contain only auto-persisted auth secrets. Older real
    # configs have at least one app settings section beyond those secrets.
    return any(key != "auth" for key in file_data)


def _migrate_classification_use_cuda(classification_data: dict[str, Any]) -> None:
    """Back-compat mapping for older configs predating the inference_provider selector."""
    if "inference_provider" not in classification_data and "use_cuda" in classification_data:
        classification_data["inference_provider"] = "cuda" if bool(classification_data.get("use_cuda")) else "cpu"


def _migrate_llm_legacy_prompts(llm_data: dict[str, Any]) -> None:
    """Upgrade untouched legacy LLM default prompt templates to the paragraph defaults."""
    if llm_data.get("analysis_prompt_template") == LEGACY_DEFAULT_AI_ANALYSIS_PROMPT:
        llm_data["analysis_prompt_template"] = DEFAULT_AI_ANALYSIS_PROMPT
    if llm_data.get("conversation_prompt_template") == LEGACY_DEFAULT_AI_CONVERSATION_PROMPT:
        llm_data["conversation_prompt_template"] = DEFAULT_AI_CONVERSATION_PROMPT


def _migrate_color_theme_default(appearance_data: dict[str, Any]) -> None:
    """Migrate the legacy teal 'default' colour theme to 'bluetit' once."""
    if not appearance_data.get("color_theme_default_migrated"):
        if appearance_data.get("color_theme") == "default":
            appearance_data["color_theme"] = "bluetit"
        appearance_data["color_theme_default_migrated"] = True


def _legacy_enrichment_summary_source(species_info_source: Any) -> str:
    if species_info_source == "wikipedia":
        return "wikipedia"
    return "inaturalist"


def migrate_legacy_config_dict(config: dict[str, Any], *, origin: str = "the restored backup") -> None:
    """Apply the same legacy config migrations as startup before validating an imported backup."""
    migrate_imported_media_controls(config, origin=origin)

    classification = config.get("classification")
    if isinstance(classification, dict):
        _migrate_classification_use_cuda(classification)

    llm = config.get("llm")
    if isinstance(llm, dict):
        _migrate_llm_legacy_prompts(llm)

    telemetry = config.get("telemetry")
    if isinstance(telemetry, dict):
        for key, value in list(telemetry.items()):
            if key.endswith("url") and isinstance(value, str):
                telemetry[key] = telemetry_service_url(value)

    notifications = config.get("notifications")
    if isinstance(notifications, dict):
        filters = notifications.get("filters")
        if isinstance(filters, dict):
            filters["species_mode"] = _infer_notification_species_mode(filters)

    auth = config.get("auth")
    if isinstance(auth, dict):
        if "initial_setup_complete" not in auth:
            auth["initial_setup_complete"] = _legacy_config_implies_completed_setup(config)
    elif "auth" not in config:
        config["auth"] = {"initial_setup_complete": _legacy_config_implies_completed_setup(config)}

    if "species_info_source" in config and "enrichment" not in config:
        config["enrichment"] = {"summary_source": _legacy_enrichment_summary_source(config.get("species_info_source"))}

    appearance = config.get("appearance")
    if isinstance(appearance, dict):
        _migrate_color_theme_default(appearance)
    elif "appearance" not in config:
        config["appearance"] = {"color_theme_default_migrated": True}


_FLAT_ENV_SECTIONS: tuple[str, ...] = (
    "frigate",
    "maintenance",
    "media_cache",
    "birdweather",
    "ha_weather",
    "ebird",
    "inaturalist",
    "enrichment",
    "llm",
    "telemetry",
    "accessibility",
    "auth",
    "public_access",
    "system",
    "appearance",
    "visits",
)

_NOTIFICATION_TOP_ENV_KEYS: frozenset[str] = frozenset(
    {
        "notification_language",
        "instance_url",
        "link_target",
        "mode",
        "notify_on_insert",
        "notify_on_update",
        "delay_until_video",
        "video_fallback_timeout",
        "notification_cooldown_minutes",
        "camera_offline_enabled",
        "camera_offline_grace_seconds",
        "camera_offline_notify_recovery",
    }
)

_TOP_LEVEL_ENV_MAP: dict[str, str] = {
    "species_info_source": "SPECIES_INFO__SOURCE",
    "date_format": "DISPLAY__DATE_FORMAT",
    "time_format": "DISPLAY__TIME_FORMAT",
}


def _environment_variables_by_field(config: dict[str, Any], env: Mapping[str, str]) -> dict[str, str]:
    """The variable that is set for each dotted config field, for the fields one is set for."""
    pinned: dict[str, str] = {}

    for field, env_key in _TOP_LEVEL_ENV_MAP.items():
        if field in config and env_key in env:
            pinned[field] = env_key

    for section in _FLAT_ENV_SECTIONS:
        section_data = config.get(section)
        if not isinstance(section_data, dict):
            continue
        prefix = section.upper()
        for key in section_data:
            if section == "frigate" and key == "camera_audio_mapping":
                continue
            if section == "auth" and key == "session_version":
                continue
            env_key = f"{prefix}__{key.upper()}"
            if env_key in env:
                pinned[f"{section}.{key}"] = env_key

    classification = config.get("classification")
    if isinstance(classification, dict):
        for key in classification:
            names = [name for name in CLASSIFICATION_ENV_OVERRIDES.get(key, ()) if name in env]
            if key == "inference_provider" and names and not env[names[0]]:
                # An empty provider falls through to the older variable, as it does when loading.
                names.reverse()
            if names:
                env_key = names[0]
                pinned[f"classification.{key}"] = env_key

    notifications = config.get("notifications")
    if isinstance(notifications, dict):
        for sub in ("discord", "pushover", "telegram", "email"):
            sub_data = notifications.get(sub)
            if not isinstance(sub_data, dict):
                continue
            for key in sub_data:
                env_key = f"NOTIFICATIONS__{sub.upper()}__{key.upper()}"
                if env_key in env:
                    pinned[f"notifications.{sub}.{key}"] = env_key
        for key in _NOTIFICATION_TOP_ENV_KEYS:
            env_key = f"NOTIFICATIONS__{key.upper()}"
            if key in notifications and env_key in env:
                pinned[f"notifications.{key}"] = env_key

    return pinned


def find_env_overridden_fields(config: dict[str, Any], environ: Mapping[str, str] | None = None) -> list[str]:
    """Return dotted config field paths currently pinned by environment variables.

    Environment variables take precedence over config.json on startup, so an
    import reports any overlapping fields to the owner.
    """
    return sorted(_environment_variables_by_field(config, os.environ if environ is None else environ))


def _field_value(config: dict[str, Any], dotted_field: str) -> Any:
    value: Any = config
    for part in dotted_field.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _as_saved(field: str, value: Any) -> Any:
    """A value as a save would write it, so tidying alone is not a change.

    Only addresses and names that a save trims are trimmed here. A password, a broker name or a
    Frigate topic is used exactly as it is set, so a space or slash there is a real difference.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        return value
    if field == "auth.sso_oidc_issuer_url":
        return value.strip()
    if field.endswith("_url"):
        return value.strip().rstrip("/")
    if field == "frigate.refill_topic" or (field.startswith("ha_weather.") and field.endswith("_entity")):
        return value.strip()
    return value


def find_settings_undone_at_restart(
    current: dict[str, Any], at_start: dict[str, Any], environ: Mapping[str, str] | None = None
) -> list[str]:
    """Name the environment variables whose value will replace a choice made since the app started.

    ``at_start`` is the configuration as it was loaded, so for a field with a variable set it holds
    that variable's value. The stock Compose file sets the Frigate and broker addresses, which is
    how an address corrected in the setup wizard was lost at the next container update.
    """
    env = os.environ if environ is None else environ
    return sorted(
        {
            env_key
            for field, env_key in _environment_variables_by_field(current, env).items()
            if _as_saved(field, _field_value(current, field)) != _as_saved(field, _field_value(at_start, field))
        }
    )


def load_settings_instance(settings_cls: type[Any], config_path: Path) -> Any:
    # API Key
    api_key = os.environ.get("YA_WAMF_API_KEY", None)

    # Build frigate settings from environment variables
    frigate_data = {
        "frigate_url": os.environ.get("FRIGATE__FRIGATE_URL", "http://frigate:5000"),
        "frigate_external_url": os.environ.get("FRIGATE__FRIGATE_EXTERNAL_URL", ""),
        "frigate_auth_token": os.environ.get("FRIGATE__FRIGATE_AUTH_TOKEN", None),
        "main_topic": os.environ.get("FRIGATE__MAIN_TOPIC", "frigate"),
        "classification_image_source": os.environ.get("FRIGATE__CLASSIFICATION_IMAGE_SOURCE", "frigate_snapshot"),
        "recording_frame_delay_seconds": float(
            os.environ.get(
                "FRIGATE__RECORDING_FRAME_DELAY_SECONDS", os.environ.get("RECORDING_FRAME_READY_SECONDS", "12")
            )
        ),
        "clips_enabled": os.environ.get("FRIGATE__CLIPS_ENABLED", "true").lower() == "true",
        "recording_clip_enabled": os.environ.get("FRIGATE__RECORDING_CLIP_ENABLED", "false").lower() == "true",
        "recording_clip_before_seconds": int(os.environ.get("FRIGATE__RECORDING_CLIP_BEFORE_SECONDS", "30")),
        "recording_clip_after_seconds": int(os.environ.get("FRIGATE__RECORDING_CLIP_AFTER_SECONDS", "90")),
        "mqtt_server": os.environ.get("FRIGATE__MQTT_SERVER", "mqtt"),
        "mqtt_port": int(os.environ.get("FRIGATE__MQTT_PORT", "1883")),
        "mqtt_auth": os.environ.get("FRIGATE__MQTT_AUTH", "false").lower() == "true",
        "mqtt_username": os.environ.get("FRIGATE__MQTT_USERNAME", ""),
        "mqtt_password": os.environ.get("FRIGATE__MQTT_PASSWORD", ""),
        "birdnet_enabled": os.environ.get("FRIGATE__BIRDNET_ENABLED", "true").lower() == "true",
        "audio_topic": os.environ.get("FRIGATE__AUDIO_TOPIC", "birdnet/text"),
        "refill_topic": os.environ.get("FRIGATE__REFILL_TOPIC", ""),
        "birdnet_url": os.environ.get("FRIGATE__BIRDNET_URL", ""),
        "birdnet_external_url": os.environ.get("FRIGATE__BIRDNET_EXTERNAL_URL", ""),
        "camera_audio_mapping": {},
        "garden_motion_confidence": float(os.environ.get("FRIGATE__GARDEN_MOTION_CONFIDENCE", "0.5")),
        "garden_notifications_enabled": os.environ.get("FRIGATE__GARDEN_NOTIFICATIONS_ENABLED", "false").lower()
        == "true",
        "garden_notification_channels": json.loads(os.environ.get("FRIGATE__GARDEN_NOTIFICATION_CHANNELS", "[]")),
        "garden_automatic_naming": os.environ.get("FRIGATE__GARDEN_AUTOMATIC_NAMING", "true").lower() == "true",
        "garden_naming_threshold": float(os.environ.get("FRIGATE__GARDEN_NAMING_THRESHOLD", "0.8")),
        "garden_notifications_include_photo": os.environ.get(
            "FRIGATE__GARDEN_NOTIFICATIONS_INCLUDE_PHOTO", "true"
        ).lower()
        == "true",
        "garden_domestic_birds": json.loads(os.environ.get("FRIGATE__GARDEN_DOMESTIC_BIRDS", "[]")),
    }
    # Absent unless set, so FrigateSettings can derive it from the channels a saved config chose.
    if "FRIGATE__GARDEN_NOTIFICATIONS_USE_BIRD_CHANNELS" in os.environ:
        frigate_data["garden_notifications_use_bird_channels"] = (
            os.environ["FRIGATE__GARDEN_NOTIFICATIONS_USE_BIRD_CHANNELS"].lower() == "true"
        )

    # Maintenance settings
    maintenance_data = {
        "retention_days": int(os.environ.get("MAINTENANCE__RETENTION_DAYS", "0")),
        "cleanup_enabled": os.environ.get("MAINTENANCE__CLEANUP_ENABLED", "true").lower() == "true",
        "max_concurrent": int(os.environ.get("MAINTENANCE__MAX_CONCURRENT", "1")),
        "auto_delete_missing_clips": os.environ.get("MAINTENANCE__AUTO_DELETE_MISSING_CLIPS", "false").lower()
        == "true",
    }
    if "MAINTENANCE__FRIGATE_MISSING_BEHAVIOR" in os.environ:
        maintenance_data["frigate_missing_behavior"] = os.environ["MAINTENANCE__FRIGATE_MISSING_BEHAVIOR"]
    # The legacy purge flags are read too, and mapped by the model validator, so
    # a deployment already setting them keeps its exact behaviour.
    for legacy_key in ("AUTO_PURGE_MISSING_CLIPS", "AUTO_PURGE_MISSING_SNAPSHOTS"):
        env_name = f"MAINTENANCE__{legacy_key}"
        if env_name in os.environ:
            maintenance_data[legacy_key.lower()] = os.environ[env_name].lower() == "true"
    if "MAINTENANCE__MEDIA_INTEGRITY_SCAN_ENABLED" in os.environ:
        maintenance_data["media_integrity_scan_enabled"] = (
            os.environ["MAINTENANCE__MEDIA_INTEGRITY_SCAN_ENABLED"].lower() == "true"
        )
    if "MAINTENANCE__MEDIA_INTEGRITY_SCAN_MEDIA" in os.environ:
        maintenance_data["media_integrity_scan_media"] = os.environ["MAINTENANCE__MEDIA_INTEGRITY_SCAN_MEDIA"]
    for numeric_key in ("MEDIA_INTEGRITY_SCAN_INTERVAL_HOURS", "MEDIA_INTEGRITY_SCAN_BATCH_SIZE"):
        env_name = f"MAINTENANCE__{numeric_key}"
        if env_name in os.environ:
            try:
                maintenance_data[numeric_key.lower()] = int(os.environ[env_name])
            except ValueError:
                log.warning("Ignoring non-numeric maintenance override", variable=env_name)

    # Classification settings (loaded from file and selected env vars)
    legacy_use_cuda_env = os.environ.get("CLASSIFICATION__USE_CUDA")
    env_inference_provider = os.environ.get("CLASSIFICATION__INFERENCE_PROVIDER")
    if env_inference_provider:
        default_inference_provider = env_inference_provider
    elif legacy_use_cuda_env is not None:
        default_inference_provider = "cuda" if legacy_use_cuda_env.lower() == "true" else "cpu"
    else:
        default_inference_provider = "auto"

    classification_data = {
        "model": BUNDLED_CLASSIFIER_FILE,
        "threshold": 0.7,
        "min_confidence": 0.4,
        "blocked_labels": [],
        "blocked_species": [],
        "held_species": [],
        "notify_on_held_species": False,
        "unknown_bird_labels": ["background", "Background"],
        "trust_frigate_sublabel": True,
        "write_frigate_sublabel": os.environ.get("CLASSIFICATION__WRITE_FRIGATE_SUBLABEL", "true").lower() == "true",
        "display_common_names": True,
        "scientific_name_primary": False,
        "personalized_rerank_enabled": os.environ.get("CLASSIFICATION__PERSONALIZED_RERANK_ENABLED", "false").lower()
        == "true",
        "auto_video_classification": os.environ.get("CLASSIFICATION__AUTO_VIDEO_CLASSIFICATION", "false").lower()
        == "true",
        "video_classification_delay": int(os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_DELAY", "30")),
        "video_classification_max_retries": int(
            os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_RETRIES", "3")
        ),
        "video_classification_retry_interval": int(
            os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_RETRY_INTERVAL", "15")
        ),
        "video_classification_max_concurrent": int(
            os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_MAX_CONCURRENT", "1")
        ),
        "video_classification_failure_threshold": int(os.environ.get("CLASSIFICATION__VIDEO_FAILURE_THRESHOLD", "5")),
        "video_classification_failure_window_minutes": int(
            os.environ.get("CLASSIFICATION__VIDEO_FAILURE_WINDOW_MINUTES", "10")
        ),
        "video_classification_failure_cooldown_minutes": int(
            os.environ.get("CLASSIFICATION__VIDEO_FAILURE_COOLDOWN_MINUTES", "15")
        ),
        "video_classification_timeout_seconds": int(
            os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_TIMEOUT_SECONDS", "180")
        ),
        "video_classification_stale_minutes": int(
            os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_STALE_MINUTES", "15")
        ),
        "video_classification_frames": int(os.environ.get("CLASSIFICATION__VIDEO_CLASSIFICATION_FRAMES", "15")),
        "strict_non_finite_output": (
            os.environ.get(
                "CLASSIFICATION__STRICT_NON_FINITE_OUTPUT",
                os.environ.get("CLASSIFIER_STRICT_NON_FINITE_OUTPUT", "true"),
            ).lower()
            == "true"
        ),
        "inference_provider": default_inference_provider,
        "image_execution_mode": os.environ.get("CLASSIFICATION__IMAGE_EXECUTION_MODE", "subprocess"),
        # Unset means "derive from the configured concurrency" (#312).
        "live_worker_count": _optional_int(os.environ.get("CLASSIFICATION__LIVE_WORKER_COUNT")),
        "background_worker_count": _optional_int(os.environ.get("CLASSIFICATION__BACKGROUND_WORKER_COUNT")),
        "worker_heartbeat_timeout_seconds": float(
            os.environ.get("CLASSIFICATION__WORKER_HEARTBEAT_TIMEOUT_SECONDS", "5.0")
        ),
        "video_worker_heartbeat_timeout_seconds": float(
            os.environ.get("CLASSIFICATION__VIDEO_WORKER_HEARTBEAT_TIMEOUT_SECONDS", "30.0")
        ),
        "worker_hard_deadline_seconds": float(
            os.environ.get("CLASSIFICATION__WORKER_HARD_DEADLINE_SECONDS", DEFAULT_WORKER_HARD_DEADLINE_SECONDS)
        ),
        "background_worker_hard_deadline_seconds": float(
            os.environ.get("CLASSIFICATION__BACKGROUND_WORKER_HARD_DEADLINE_SECONDS", "120.0")
        ),
        # Startup runs hardware probes and, on an accelerator, a model compile
        # that can take tens of seconds; a 20s budget flapped worker startup on
        # exactly that hardware once subprocess became the default (#312).
        "worker_ready_timeout_seconds": float(os.environ.get("CLASSIFICATION__WORKER_READY_TIMEOUT_SECONDS", "60.0")),
        "worker_restart_window_seconds": float(os.environ.get("CLASSIFICATION__WORKER_RESTART_WINDOW_SECONDS", "60.0")),
        "worker_restart_threshold": int(os.environ.get("CLASSIFICATION__WORKER_RESTART_THRESHOLD", "3")),
        "worker_breaker_cooldown_seconds": float(
            os.environ.get("CLASSIFICATION__WORKER_BREAKER_COOLDOWN_SECONDS", "60.0")
        ),
        "live_event_stale_drop_seconds": float(os.environ.get("CLASSIFICATION__LIVE_EVENT_STALE_DROP_SECONDS", "30.0")),
        "live_event_coalescing_enabled": os.environ.get("CLASSIFICATION__LIVE_EVENT_COALESCING_ENABLED", "true").lower()
        == "true",
        "ai_pricing_json": os.environ.get("CLASSIFICATION__AI_PRICING_JSON", "[]"),
        "max_classification_results": int(os.environ.get("CLASSIFICATION__MAX_CLASSIFICATION_RESULTS", "5")),
        "bird_crop_source_priority": os.environ.get("CLASSIFICATION__BIRD_CROP_SOURCE_PRIORITY", "frigate_hints_first"),
        "secondary_model_id": (os.environ.get("CLASSIFICATION__SECONDARY_MODEL_ID") or "").strip() or None,
        "secondary_model_idle_unload_seconds": (
            _parse_secondary_model_idle_unload_seconds(
                os.environ["CLASSIFICATION__SECONDARY_MODEL_IDLE_UNLOAD_SECONDS"],
                source="env",
            )
            if "CLASSIFICATION__SECONDARY_MODEL_IDLE_UNLOAD_SECONDS" in os.environ
            else 90
        ),
    }

    # Media cache settings
    media_cache_data: dict[str, Any] = {
        "cache_clips": os.environ.get("MEDIA_CACHE__CACHE_CLIPS", "false").lower()
        == "true",  # Disabled by default to avoid blocking
        "high_quality_event_snapshots": os.environ.get("MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOTS", "false").lower()
        == "true",
        "high_quality_event_snapshot_bird_crop": os.environ.get(
            "MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOT_BIRD_CROP", "false"
        ).lower()
        == "true",
        "high_quality_event_snapshot_jpeg_quality": int(
            os.environ.get("MEDIA_CACHE__HIGH_QUALITY_EVENT_SNAPSHOT_JPEG_QUALITY", "90")
        ),
        "retention_days": int(os.environ.get("MEDIA_CACHE__RETENTION_DAYS", "0")),
        "per_species_minimum": int(os.environ.get("MEDIA_CACHE__PER_SPECIES_MINIMUM", "0")),
        "per_species_maximum": int(os.environ.get("MEDIA_CACHE__PER_SPECIES_MAXIMUM", "0")),
        "max_size_mb": int(os.environ.get("MEDIA_CACHE__MAX_SIZE_MB", "0")),
        "automatic_multi_bird_scan": os.environ.get("MEDIA_CACHE__AUTOMATIC_MULTI_BIRD_SCAN", "false").lower()
        == "true",
        "bird_scan_mode": os.environ.get("MEDIA_CACHE__BIRD_SCAN_MODE", "intensive"),
        "storage_controls_migrated": False,
    }
    # The removed "Media Cache" and "Snapshots" switches (#622), read only to migrate them.
    legacy_media_switches: dict[str, bool] = {
        key: os.environ[env_key].strip().lower() == "true"
        for key, env_key in LEGACY_MEDIA_SWITCH_ENV.items()
        if env_key in os.environ
    }

    # Location settings
    location_data = {"latitude": None, "longitude": None, "automatic": True, "weather_unit_system": "metric"}

    # BirdWeather settings
    birdweather_data = {
        "enabled": os.environ.get("BIRDWEATHER__ENABLED", "false").lower() == "true",
        "station_token": os.environ.get("BIRDWEATHER__STATION_TOKEN", None),
    }

    # Home Assistant weather settings (#277). Every field is optional: an
    # absent section means the forecast provider stays the source.
    ha_weather_data = {
        "enabled": os.environ.get("HA_WEATHER__ENABLED", "false").lower() == "true",
        "base_url": os.environ.get("HA_WEATHER__BASE_URL", None),
        "access_token": os.environ.get("HA_WEATHER__ACCESS_TOKEN", None),
        "weather_entity": os.environ.get("HA_WEATHER__WEATHER_ENTITY", None),
    }

    # eBird settings
    ebird_data = {
        "enabled": os.environ.get("EBIRD__ENABLED", "false").lower() == "true",
        "api_key": os.environ.get("EBIRD__API_KEY", None),
        "default_radius_km": int(os.environ.get("EBIRD__DEFAULT_RADIUS_KM", "25")),
        "default_days_back": int(os.environ.get("EBIRD__DEFAULT_DAYS_BACK", "14")),
        "max_results": int(os.environ.get("EBIRD__MAX_RESULTS", "25")),
        "locale": os.environ.get("EBIRD__LOCALE", "en"),
    }

    # iNaturalist settings
    inaturalist_data = {
        "enabled": os.environ.get("INATURALIST__ENABLED", "false").lower() == "true",
        "client_id": os.environ.get("INATURALIST__CLIENT_ID", None),
        "client_secret": os.environ.get("INATURALIST__CLIENT_SECRET", None),
        "default_latitude": None,
        "default_longitude": None,
        "default_place_guess": None,
    }

    # Enrichment settings
    enrichment_data = {
        "mode": os.environ.get("ENRICHMENT__MODE", "per_enrichment"),
        "single_provider": os.environ.get("ENRICHMENT__SINGLE_PROVIDER", "wikipedia"),
        "summary_source": os.environ.get("ENRICHMENT__SUMMARY_SOURCE", "wikipedia"),
        "taxonomy_source": os.environ.get("ENRICHMENT__TAXONOMY_SOURCE", "inaturalist"),
        "sightings_source": os.environ.get("ENRICHMENT__SIGHTINGS_SOURCE", "disabled"),
        "seasonality_source": os.environ.get("ENRICHMENT__SEASONALITY_SOURCE", "disabled"),
        "rarity_source": os.environ.get("ENRICHMENT__RARITY_SOURCE", "disabled"),
        "links_sources": [
            s.strip()
            for s in os.environ.get("ENRICHMENT__LINKS_SOURCES", "wikipedia,inaturalist").split(",")
            if s.strip()
        ],
    }

    # LLM settings
    llm_data = {
        "enabled": os.environ.get("LLM__ENABLED", "false").lower() == "true",
        "provider": os.environ.get("LLM__PROVIDER", "gemini"),
        "api_key": os.environ.get("LLM__API_KEY", None),
        "model": os.environ.get("LLM__MODEL", DEFAULT_LLM_MODEL),
        "analysis_prompt_template": os.environ.get("LLM__ANALYSIS_PROMPT_TEMPLATE", DEFAULT_AI_ANALYSIS_PROMPT),
        "conversation_prompt_template": os.environ.get(
            "LLM__CONVERSATION_PROMPT_TEMPLATE", DEFAULT_AI_CONVERSATION_PROMPT
        ),
        "chart_prompt_template": os.environ.get("LLM__CHART_PROMPT_TEMPLATE", DEFAULT_AI_CHART_PROMPT),
    }

    # Telemetry settings
    telemetry_data = {
        "enabled": os.environ.get("TELEMETRY__ENABLED", "false").lower() == "true",
        "url": os.environ.get("TELEMETRY__URL", f"{TELEMETRY_SERVICE}/heartbeat"),
        "installation_id": os.environ.get("TELEMETRY__INSTALLATION_ID", None),
        "health_enabled": os.environ.get("TELEMETRY__HEALTH_ENABLED", "false").lower() == "true",
        "health_url": os.environ.get("TELEMETRY__HEALTH_URL", f"{TELEMETRY_SERVICE}/health-issues"),
    }

    # Notification settings
    notifications_data = {
        "discord": {
            "enabled": os.environ.get("NOTIFICATIONS__DISCORD__ENABLED", "false").lower() == "true",
            "webhook_url": os.environ.get("NOTIFICATIONS__DISCORD__WEBHOOK_URL", None),
            "username": os.environ.get("NOTIFICATIONS__DISCORD__USERNAME", "YA-WAMF"),
            "include_snapshot": os.environ.get("NOTIFICATIONS__DISCORD__INCLUDE_SNAPSHOT", "true").lower() == "true",
        },
        "pushover": {
            "enabled": os.environ.get("NOTIFICATIONS__PUSHOVER__ENABLED", "false").lower() == "true",
            "user_key": os.environ.get("NOTIFICATIONS__PUSHOVER__USER_KEY", None),
            "api_token": os.environ.get("NOTIFICATIONS__PUSHOVER__API_TOKEN", None),
            "priority": int(os.environ.get("NOTIFICATIONS__PUSHOVER__PRIORITY", "0")),
            "include_snapshot": os.environ.get("NOTIFICATIONS__PUSHOVER__INCLUDE_SNAPSHOT", "true").lower() == "true",
        },
        "telegram": {
            "enabled": os.environ.get("NOTIFICATIONS__TELEGRAM__ENABLED", "false").lower() == "true",
            "bot_token": os.environ.get("NOTIFICATIONS__TELEGRAM__BOT_TOKEN", None),
            "chat_id": os.environ.get("NOTIFICATIONS__TELEGRAM__CHAT_ID", None),
            "include_snapshot": os.environ.get("NOTIFICATIONS__TELEGRAM__INCLUDE_SNAPSHOT", "true").lower() == "true",
        },
        "email": {
            "enabled": os.environ.get("NOTIFICATIONS__EMAIL__ENABLED", "false").lower() == "true",
            "only_on_end": os.environ.get("NOTIFICATIONS__EMAIL__ONLY_ON_END", "false").lower() == "true",
            "use_oauth": os.environ.get("NOTIFICATIONS__EMAIL__USE_OAUTH", "false").lower() == "true",
            "oauth_provider": os.environ.get("NOTIFICATIONS__EMAIL__OAUTH_PROVIDER", None),
            "gmail_client_id": os.environ.get("NOTIFICATIONS__EMAIL__GMAIL_CLIENT_ID", None),
            "gmail_client_secret": os.environ.get("NOTIFICATIONS__EMAIL__GMAIL_CLIENT_SECRET", None),
            "outlook_client_id": os.environ.get("NOTIFICATIONS__EMAIL__OUTLOOK_CLIENT_ID", None),
            "outlook_client_secret": os.environ.get("NOTIFICATIONS__EMAIL__OUTLOOK_CLIENT_SECRET", None),
            "smtp_host": os.environ.get("NOTIFICATIONS__EMAIL__SMTP_HOST", None),
            "smtp_port": int(os.environ.get("NOTIFICATIONS__EMAIL__SMTP_PORT", "587")),
            "smtp_username": os.environ.get("NOTIFICATIONS__EMAIL__SMTP_USERNAME", None),
            "smtp_password": os.environ.get("NOTIFICATIONS__EMAIL__SMTP_PASSWORD", None),
            "smtp_use_tls": os.environ.get("NOTIFICATIONS__EMAIL__SMTP_USE_TLS", "true").lower() == "true",
            "from_email": os.environ.get("NOTIFICATIONS__EMAIL__FROM_EMAIL", None),
            "to_email": os.environ.get("NOTIFICATIONS__EMAIL__TO_EMAIL", None),
            "include_snapshot": os.environ.get("NOTIFICATIONS__EMAIL__INCLUDE_SNAPSHOT", "true").lower() == "true",
            "dashboard_url": os.environ.get("NOTIFICATIONS__EMAIL__DASHBOARD_URL", None),
        },
        "filters": {
            "species_mode": "none",
            "species_whitelist": [],
            "species_whitelist_structured": [],
            "species_blacklist_structured": [],
            "min_confidence": 0.7,
            "audio_confirmed_only": False,
            "camera_filters": {},
        },
        "notification_language": os.environ.get("NOTIFICATIONS__NOTIFICATION_LANGUAGE", "en"),
        "instance_url": os.environ.get("NOTIFICATIONS__INSTANCE_URL", None),
        "link_target": os.environ.get("NOTIFICATIONS__LINK_TARGET", "yawamf"),
        "mode": os.environ.get("NOTIFICATIONS__MODE", "standard"),
        "notify_on_insert": os.environ.get("NOTIFICATIONS__NOTIFY_ON_INSERT", "true").lower() == "true",
        "notify_on_update": os.environ.get("NOTIFICATIONS__NOTIFY_ON_UPDATE", "false").lower() == "true",
        "delay_until_video": os.environ.get("NOTIFICATIONS__DELAY_UNTIL_VIDEO", "false").lower() == "true",
        "video_fallback_timeout": int(os.environ.get("NOTIFICATIONS__VIDEO_FALLBACK_TIMEOUT", "45")),
        "notification_cooldown_minutes": int(os.environ.get("NOTIFICATIONS__NOTIFICATION_COOLDOWN_MINUTES", "0")),
        "camera_offline_enabled": (
            _parse_camera_offline_bool(
                os.environ["NOTIFICATIONS__CAMERA_OFFLINE_ENABLED"],
                field="camera_offline_enabled",
                default=False,
                source="env",
            )
            if "NOTIFICATIONS__CAMERA_OFFLINE_ENABLED" in os.environ
            else False
        ),
        "camera_offline_grace_seconds": (
            _parse_camera_offline_grace_seconds(
                os.environ["NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS"],
                source="env",
            )
            if "NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS" in os.environ
            else 120
        ),
        "camera_offline_notify_recovery": (
            _parse_camera_offline_bool(
                os.environ["NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY"],
                field="camera_offline_notify_recovery",
                default=True,
                source="env",
            )
            if "NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY" in os.environ
            else True
        ),
    }

    # Accessibility settings
    accessibility_data = {
        "high_contrast": os.environ.get("ACCESSIBILITY__HIGH_CONTRAST", "false").lower() == "true",
        "dyslexia_font": os.environ.get("ACCESSIBILITY__DYSLEXIA_FONT", "false").lower() == "true",
        "reduced_motion": os.environ.get("ACCESSIBILITY__REDUCED_MOTION", "false").lower() == "true",
        "live_announcements": os.environ.get("ACCESSIBILITY__LIVE_ANNOUNCEMENTS", "true").lower() == "true",
    }

    # Authentication settings
    auth_data = {
        "initial_setup_complete": os.environ.get("AUTH__INITIAL_SETUP_COMPLETE", "false").lower() == "true",
        "enabled": os.environ.get("AUTH__ENABLED", "false").lower() == "true",
        "username": os.environ.get("AUTH__USERNAME", "admin"),
        "password_hash": os.environ.get("AUTH__PASSWORD_HASH", None),
        "session_secret": os.environ.get("AUTH__SESSION_SECRET", secrets_lib.token_urlsafe(32)),
        "oauth_token_secret": os.environ.get("AUTH__OAUTH_TOKEN_SECRET", None),
        "session_expiry_hours": int(os.environ.get("AUTH__SESSION_EXPIRY_HOURS", "168")),
        "recovery_email": (os.environ.get("AUTH__RECOVERY_EMAIL") or "").strip() or None,
        "sso_google_enabled": os.environ.get("AUTH__SSO_GOOGLE_ENABLED", "false").lower() == "true",
        "sso_google_client_id": (os.environ.get("AUTH__SSO_GOOGLE_CLIENT_ID") or "").strip() or None,
        "sso_google_client_secret": os.environ.get("AUTH__SSO_GOOGLE_CLIENT_SECRET", None),
        "sso_google_allowed_identities": _parse_string_list_env(os.environ.get("AUTH__SSO_GOOGLE_ALLOWED_IDENTITIES")),
        "sso_github_enabled": os.environ.get("AUTH__SSO_GITHUB_ENABLED", "false").lower() == "true",
        "sso_github_client_id": (os.environ.get("AUTH__SSO_GITHUB_CLIENT_ID") or "").strip() or None,
        "sso_github_client_secret": os.environ.get("AUTH__SSO_GITHUB_CLIENT_SECRET", None),
        "sso_github_allowed_identities": _parse_string_list_env(os.environ.get("AUTH__SSO_GITHUB_ALLOWED_IDENTITIES")),
        "sso_oidc_enabled": os.environ.get("AUTH__SSO_OIDC_ENABLED", "false").lower() == "true",
        "sso_oidc_display_name": (os.environ.get("AUTH__SSO_OIDC_DISPLAY_NAME") or "").strip() or "OpenID Connect",
        "sso_oidc_issuer_url": (os.environ.get("AUTH__SSO_OIDC_ISSUER_URL") or "").strip() or None,
        "sso_oidc_client_id": (os.environ.get("AUTH__SSO_OIDC_CLIENT_ID") or "").strip() or None,
        "sso_oidc_client_secret": os.environ.get("AUTH__SSO_OIDC_CLIENT_SECRET", None),
        "sso_oidc_scopes": (os.environ.get("AUTH__SSO_OIDC_SCOPES") or "").strip() or "openid email profile",
        "sso_oidc_group_claim": (os.environ.get("AUTH__SSO_OIDC_GROUP_CLAIM") or "").strip() or "groups",
        "sso_oidc_allowed_identities": _parse_string_list_env(os.environ.get("AUTH__SSO_OIDC_ALLOWED_IDENTITIES")),
    }

    # Public access settings
    public_access_data = {
        "enabled": os.environ.get("PUBLIC_ACCESS__ENABLED", "false").lower() == "true",
        "show_camera_names": os.environ.get("PUBLIC_ACCESS__SHOW_CAMERA_NAMES", "true").lower() == "true",
        "show_ai_conversation": os.environ.get("PUBLIC_ACCESS__SHOW_AI_CONVERSATION", "false").lower() == "true",
        "allow_clip_downloads": os.environ.get("PUBLIC_ACCESS__ALLOW_CLIP_DOWNLOADS", "false").lower() == "true",
        "historical_days_mode": os.environ.get("PUBLIC_ACCESS__HISTORICAL_DAYS_MODE", "retention"),
        "show_historical_days": int(os.environ.get("PUBLIC_ACCESS__SHOW_HISTORICAL_DAYS", "7")),
        "media_days_mode": os.environ.get("PUBLIC_ACCESS__MEDIA_DAYS_MODE", "retention"),
        "media_historical_days": int(os.environ.get("PUBLIC_ACCESS__MEDIA_HISTORICAL_DAYS", "7")),
        "rate_limit_per_minute": int(os.environ.get("PUBLIC_ACCESS__RATE_LIMIT_PER_MINUTE", "30")),
        "external_base_url": os.environ.get("PUBLIC_ACCESS__EXTERNAL_BASE_URL", None),
    }

    # System settings (existing but need to initialize)
    trusted_hosts_raw = os.environ.get("SYSTEM__TRUSTED_PROXY_HOSTS", "")
    trusted_hosts = (
        [host.strip() for host in trusted_hosts_raw.split(",") if host.strip()]
        if trusted_hosts_raw
        else DEFAULT_TRUSTED_PROXY_HOSTS.copy()
    )
    trusted_hosts = _expand_trusted_hosts(trusted_hosts)
    system_data = {
        "broadcaster_max_queue_size": int(os.environ.get("SYSTEM__BROADCASTER_MAX_QUEUE_SIZE", "100")),
        "broadcaster_max_consecutive_full": int(os.environ.get("SYSTEM__BROADCASTER_MAX_CONSECUTIVE_FULL", "10")),
        "trusted_proxy_hosts": trusted_hosts,
        "debug_ui_enabled": os.environ.get("SYSTEM__DEBUG_UI_ENABLED", "false").lower() == "true",
        "beta_garden_animals": os.environ.get("SYSTEM__BETA_GARDEN_ANIMALS", "false").lower() == "true",
        "update_check_enabled": os.environ.get("SYSTEM__UPDATE_CHECK_ENABLED", "true").lower() != "false",
    }

    # Appearance settings
    appearance_data = {
        "explorer_view": os.environ.get("APPEARANCE__EXPLORER_VIEW", "cards"),
        "font_theme": os.environ.get("APPEARANCE__FONT_THEME", "classic"),
        "color_theme": os.environ.get("APPEARANCE__COLOR_THEME", "bluetit"),
    }

    visits_data: dict[str, Any] = {}
    if "VISITS__GAP_SECONDS" in os.environ:
        visits_data["gap_seconds"] = os.environ["VISITS__GAP_SECONDS"]

    species_info_source = os.environ.get("SPECIES_INFO__SOURCE", "auto")
    date_format = os.environ.get("DISPLAY__DATE_FORMAT", "locale")
    time_format = os.environ.get("DISPLAY__TIME_FORMAT", "locale")

    # Load from config file if it exists, env vars take precedence
    if config_path.exists():
        try:
            with open(config_path, "r") as f:
                file_data = json.load(f)
            # Merge file data with env vars (env vars win)
            # Only use file values if the env var is not set at all
            # (checking 'in os.environ' ensures empty strings from compose defaults are respected)
            if "frigate" in file_data:
                for key, value in file_data["frigate"].items():
                    if key == "camera_audio_mapping":
                        frigate_data[key] = value
                        continue
                    env_key = f"FRIGATE__{key.upper()}"
                    if env_key not in os.environ:
                        frigate_data[key] = value

            if "maintenance" in file_data:
                for key, value in file_data["maintenance"].items():
                    env_key = f"MAINTENANCE__{key.upper()}"
                    if env_key not in os.environ:
                        maintenance_data[key] = value

            if "classification" in file_data:
                cls_file = dict(file_data["classification"])
                _migrate_classification_use_cuda(cls_file)
                for key, value in cls_file.items():
                    if value is None:  # Guard against null values in config
                        continue
                    # Keep env vars authoritative for explicitly supported classification overrides.
                    if _classification_overridden_by_env(key):
                        continue
                    if key == "secondary_model_idle_unload_seconds":
                        value = _parse_secondary_model_idle_unload_seconds(value, source="config.json")
                    classification_data[key] = value

            if "media_cache" in file_data:
                for key, value in file_data["media_cache"].items():
                    env_key = f"MEDIA_CACHE__{key.upper()}"
                    if env_key in os.environ:
                        continue
                    if key in LEGACY_MEDIA_SWITCH_ENV:
                        legacy_media_switches[key] = _legacy_switch_on(value)
                        continue
                    media_cache_data[key] = value

            if "location" in file_data:
                location_file = file_data["location"]
                if (
                    isinstance(location_file, dict)
                    and "weather_unit_system" not in location_file
                    and location_file.get("temperature_unit") is not None
                ):
                    legacy_temperature_unit = str(location_file.get("temperature_unit")).strip().lower()
                    location_data["weather_unit_system"] = (
                        "imperial" if legacy_temperature_unit == "fahrenheit" else "metric"
                    )
                for key, value in location_file.items():
                    if value is not None:
                        location_data[key] = value

            if "birdweather" in file_data:
                for key, value in file_data["birdweather"].items():
                    env_key = f"BIRDWEATHER__{key.upper()}"
                    if env_key not in os.environ:
                        birdweather_data[key] = value

            if "ha_weather" in file_data:
                for key, value in file_data["ha_weather"].items():
                    env_key = f"HA_WEATHER__{key.upper()}"
                    if env_key not in os.environ:
                        ha_weather_data[key] = value

            if "ebird" in file_data:
                for key, value in file_data["ebird"].items():
                    env_key = f"EBIRD__{key.upper()}"
                    if env_key not in os.environ:
                        ebird_data[key] = value

            if "inaturalist" in file_data:
                for key, value in file_data["inaturalist"].items():
                    env_key = f"INATURALIST__{key.upper()}"
                    if env_key not in os.environ:
                        inaturalist_data[key] = value

            if "enrichment" in file_data:
                for key, value in file_data["enrichment"].items():
                    env_key = f"ENRICHMENT__{key.upper()}"
                    if env_key not in os.environ:
                        enrichment_data[key] = value

            if "llm" in file_data:
                for key, value in file_data["llm"].items():
                    env_key = f"LLM__{key.upper()}"
                    if env_key not in os.environ:
                        llm_data[key] = value

            # If the user never customized prompts and is still on our legacy defaults,
            # upgrade them to the newer paragraph-based defaults.
            _migrate_llm_legacy_prompts(llm_data)

            if "telemetry" in file_data:
                for key, value in file_data["telemetry"].items():
                    env_key = f"TELEMETRY__{key.upper()}"
                    if env_key not in os.environ:
                        telemetry_data[key] = value

            if "notifications" in file_data:
                # Deep merge notification settings
                n_file = file_data["notifications"]

                # Discord
                if "discord" in n_file:
                    for k, v in n_file["discord"].items():
                        env_key = f"NOTIFICATIONS__DISCORD__{k.upper()}"
                        if env_key not in os.environ:
                            notifications_data["discord"][k] = v

                # Pushover
                if "pushover" in n_file:
                    for k, v in n_file["pushover"].items():
                        env_key = f"NOTIFICATIONS__PUSHOVER__{k.upper()}"
                        if env_key not in os.environ:
                            notifications_data["pushover"][k] = v

                # Telegram
                if "telegram" in n_file:
                    for k, v in n_file["telegram"].items():
                        env_key = f"NOTIFICATIONS__TELEGRAM__{k.upper()}"
                        if env_key not in os.environ:
                            notifications_data["telegram"][k] = v

                # Email
                if "email" in n_file:
                    for k, v in n_file["email"].items():
                        env_key = f"NOTIFICATIONS__EMAIL__{k.upper()}"
                        if env_key not in os.environ:
                            notifications_data["email"][k] = v

                # Filters (file only)
                if "filters" in n_file:
                    notifications_data["filters"] = n_file["filters"]
                    notifications_data["filters"]["species_mode"] = _infer_notification_species_mode(
                        notifications_data["filters"]
                    )

                if "notification_language" in n_file:
                    env_key = "NOTIFICATIONS__NOTIFICATION_LANGUAGE"
                    if env_key not in os.environ:
                        notifications_data["notification_language"] = n_file["notification_language"]

                if "instance_url" in n_file:
                    env_key = "NOTIFICATIONS__INSTANCE_URL"
                    if env_key not in os.environ:
                        notifications_data["instance_url"] = n_file["instance_url"]

                if "link_target" in n_file:
                    env_key = "NOTIFICATIONS__LINK_TARGET"
                    if env_key not in os.environ:
                        notifications_data["link_target"] = n_file["link_target"]

                if "mode" in n_file:
                    env_key = "NOTIFICATIONS__MODE"
                    if env_key not in os.environ:
                        notifications_data["mode"] = n_file["mode"]

                if "notify_on_insert" in n_file:
                    env_key = "NOTIFICATIONS__NOTIFY_ON_INSERT"
                    if env_key not in os.environ:
                        notifications_data["notify_on_insert"] = n_file["notify_on_insert"]
                if "notify_on_update" in n_file:
                    env_key = "NOTIFICATIONS__NOTIFY_ON_UPDATE"
                    if env_key not in os.environ:
                        notifications_data["notify_on_update"] = n_file["notify_on_update"]
                if "delay_until_video" in n_file:
                    env_key = "NOTIFICATIONS__DELAY_UNTIL_VIDEO"
                    if env_key not in os.environ:
                        notifications_data["delay_until_video"] = n_file["delay_until_video"]
                if "video_fallback_timeout" in n_file:
                    env_key = "NOTIFICATIONS__VIDEO_FALLBACK_TIMEOUT"
                    if env_key not in os.environ:
                        notifications_data["video_fallback_timeout"] = n_file["video_fallback_timeout"]
                if "notification_cooldown_minutes" in n_file:
                    env_key = "NOTIFICATIONS__NOTIFICATION_COOLDOWN_MINUTES"
                    if env_key not in os.environ:
                        notifications_data["notification_cooldown_minutes"] = n_file["notification_cooldown_minutes"]
                if "camera_offline_enabled" in n_file:
                    env_key = "NOTIFICATIONS__CAMERA_OFFLINE_ENABLED"
                    if env_key not in os.environ:
                        notifications_data["camera_offline_enabled"] = _parse_camera_offline_bool(
                            n_file["camera_offline_enabled"],
                            field="camera_offline_enabled",
                            default=False,
                            source="config.json",
                        )
                if "camera_offline_grace_seconds" in n_file:
                    env_key = "NOTIFICATIONS__CAMERA_OFFLINE_GRACE_SECONDS"
                    if env_key not in os.environ:
                        notifications_data["camera_offline_grace_seconds"] = _parse_camera_offline_grace_seconds(
                            n_file["camera_offline_grace_seconds"],
                            source="config.json",
                        )
                if "camera_offline_notify_recovery" in n_file:
                    env_key = "NOTIFICATIONS__CAMERA_OFFLINE_NOTIFY_RECOVERY"
                    if env_key not in os.environ:
                        notifications_data["camera_offline_notify_recovery"] = _parse_camera_offline_bool(
                            n_file["camera_offline_notify_recovery"],
                            field="camera_offline_notify_recovery",
                            default=True,
                            source="config.json",
                        )

            if "accessibility" in file_data:
                for k, v in file_data["accessibility"].items():
                    env_key = f"ACCESSIBILITY__{k.upper()}"
                    if env_key not in os.environ:
                        accessibility_data[k] = v

            if "auth" in file_data:
                for k, v in file_data["auth"].items():
                    env_key = f"AUTH__{k.upper()}"
                    if k == "session_version" or env_key not in os.environ:
                        auth_data[k] = v
                if (
                    "initial_setup_complete" not in file_data["auth"]
                    and "AUTH__INITIAL_SETUP_COMPLETE" not in os.environ
                ):
                    auth_data["initial_setup_complete"] = _legacy_config_implies_completed_setup(file_data)
            elif "AUTH__INITIAL_SETUP_COMPLETE" not in os.environ:
                auth_data["initial_setup_complete"] = _legacy_config_implies_completed_setup(file_data)

            if "public_access" in file_data:
                for k, v in file_data["public_access"].items():
                    env_key = f"PUBLIC_ACCESS__{k.upper()}"
                    if env_key not in os.environ:
                        public_access_data[k] = v

            if "system" in file_data:
                for k, v in file_data["system"].items():
                    env_key = f"SYSTEM__{k.upper()}"
                    if env_key not in os.environ:
                        system_data[k] = v

            if "appearance" in file_data:
                for k, v in file_data["appearance"].items():
                    env_key = f"APPEARANCE__{k.upper()}"
                    if env_key not in os.environ:
                        appearance_data[k] = v

            if isinstance(file_data.get("visits"), dict):
                for k, v in file_data["visits"].items():
                    if f"VISITS__{k.upper()}" not in os.environ:
                        visits_data[k] = v

            if "species_info_source" in file_data and "SPECIES_INFO__SOURCE" not in os.environ:
                species_info_source = file_data["species_info_source"]
                # Back-compat: if enrichment isn't explicitly configured, map species_info_source to summary source.
                if "enrichment" not in file_data and "ENRICHMENT__SUMMARY_SOURCE" not in os.environ:
                    enrichment_data["summary_source"] = _legacy_enrichment_summary_source(species_info_source)

            if "date_format" in file_data and "DISPLAY__DATE_FORMAT" not in os.environ:
                date_format = file_data["date_format"]
            if "time_format" in file_data and "DISPLAY__TIME_FORMAT" not in os.environ:
                time_format = file_data["time_format"]

            log.info("Loaded config from file", path=str(config_path))
        except Exception as e:
            log.warning("Failed to load config from file", path=str(config_path), error=str(e))

    # One-time migration: the colour theme default changed from "default" (teal)
    # to "bluetit". Configs written under the old default have color_theme="default"
    # persisted even though the user never chose it, leaving existing installs stuck
    # on teal. Migrate that legacy value to bluetit once, guarded by a marker so a
    # deliberate later choice of the teal "default" theme is preserved (the marker is
    # persisted via Settings.save). An explicit APPEARANCE__COLOR_THEME env var is
    # always authoritative and never migrated.
    if "APPEARANCE__COLOR_THEME" not in os.environ:
        _migrate_color_theme_default(appearance_data)

    _migrate_media_storage_controls(media_cache_data, frigate_data, legacy_media_switches)

    if not auth_data.get("oauth_token_secret"):
        generated_oauth_secret = secrets_lib.token_urlsafe(32)
        if "AUTH__OAUTH_TOKEN_SECRET" in os.environ:
            auth_data["oauth_token_secret"] = os.environ["AUTH__OAUTH_TOKEN_SECRET"]
        elif _persist_generated_auth_secret(config_path, "oauth_token_secret", generated_oauth_secret):
            auth_data["oauth_token_secret"] = generated_oauth_secret
        else:
            # Preserve decryptability if the generated secret could not be persisted.
            auth_data["oauth_token_secret"] = auth_data["session_secret"]

    log.info(
        "MQTT config",
        server=frigate_data["mqtt_server"],
        port=frigate_data["mqtt_port"],
        auth=frigate_data["mqtt_auth"],
    )
    log.info("Maintenance config", retention_days=maintenance_data["retention_days"])
    log.info(
        "Classification config",
        threshold=classification_data["threshold"],
        min_confidence=classification_data["min_confidence"],
        blocked_labels=classification_data["blocked_labels"],
        blocked_species=classification_data.get("blocked_species", []),
        held_species=classification_data.get("held_species", []),
        notify_on_held_species=classification_data.get("notify_on_held_species", False),
        unknown_bird_labels=classification_data["unknown_bird_labels"],
        trust_frigate_sublabel=classification_data["trust_frigate_sublabel"],
        write_frigate_sublabel=classification_data["write_frigate_sublabel"],
        display_common_names=classification_data["display_common_names"],
        scientific_name_primary=classification_data["scientific_name_primary"],
        personalized_rerank_enabled=classification_data.get("personalized_rerank_enabled", False),
        inference_provider=classification_data.get("inference_provider", "auto"),
    )
    log.info(
        "Media cache config",
        cache_clips=media_cache_data["cache_clips"],
        high_quality_event_snapshots=media_cache_data["high_quality_event_snapshots"],
        high_quality_event_snapshot_bird_crop=media_cache_data["high_quality_event_snapshot_bird_crop"],
        high_quality_event_snapshot_jpeg_quality=media_cache_data["high_quality_event_snapshot_jpeg_quality"],
        retention_days=media_cache_data["retention_days"],
        per_species_minimum=media_cache_data["per_species_minimum"],
    )
    log.info("BirdWeather config", enabled=birdweather_data["enabled"])
    log.info("eBird config", enabled=ebird_data["enabled"])
    log.info("iNaturalist config", enabled=inaturalist_data["enabled"])
    log.info("Enrichment config", mode=enrichment_data["mode"])
    log.info("LLM config", enabled=llm_data["enabled"], provider=llm_data["provider"])
    log.info(
        "Telemetry config",
        enabled=telemetry_data["enabled"],
        has_installation_id=bool(telemetry_data["installation_id"]),
    )
    log.info(
        "Notification config",
        discord=notifications_data["discord"]["enabled"],
        pushover=notifications_data["pushover"]["enabled"],
        telegram=notifications_data["telegram"]["enabled"],
    )
    log.info(
        "Auth config",
        enabled=auth_data["enabled"],
        username=auth_data["username"],
        has_password=auth_data["password_hash"] is not None,
        has_recovery_email=bool(auth_data.get("recovery_email")),
        sso_google_enabled=bool(auth_data.get("sso_google_enabled")),
        sso_github_enabled=bool(auth_data.get("sso_github_enabled")),
        sso_oidc_enabled=bool(auth_data.get("sso_oidc_enabled")),
        initial_setup_complete=auth_data["initial_setup_complete"],
    )
    log.info(
        "Public access config",
        enabled=public_access_data["enabled"],
        historical_days=public_access_data["show_historical_days"],
        media_historical_days=public_access_data["media_historical_days"],
        external_base_url=bool(public_access_data.get("external_base_url")),
    )

    return settings_cls(
        frigate=FrigateSettings(**frigate_data),
        classification=ClassificationSettings(**classification_data),
        maintenance=MaintenanceSettings(**maintenance_data),
        media_cache=MediaCacheSettings(**media_cache_data),
        location=LocationSettings(**location_data),
        birdweather=BirdWeatherSettings(**birdweather_data),
        ha_weather=HomeAssistantWeatherSettings(**ha_weather_data),
        ebird=EbirdSettings(**ebird_data),
        inaturalist=InaturalistSettings(**inaturalist_data),
        enrichment=EnrichmentSettings(**enrichment_data),
        llm=LLMSettings(**llm_data),
        telemetry=TelemetrySettings(
            **{
                key: telemetry_service_url(value) if key.endswith("url") else value
                for key, value in telemetry_data.items()
            }
        ),
        notifications=NotificationSettings(**notifications_data),
        accessibility=AccessibilitySettings(**accessibility_data),
        appearance=AppearanceSettings(**appearance_data),
        system=SystemSettings(**system_data),
        visits=_visit_settings(visits_data),
        auth=AuthSettings(**auth_data),
        public_access=PublicAccessSettings(**public_access_data),
        species_info_source=species_info_source,
        date_format=date_format,
        time_format=time_format,
        api_key=api_key,
    )
