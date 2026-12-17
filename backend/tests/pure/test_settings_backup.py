import pytest
from fastapi import HTTPException

from app.auth import hash_password, is_valid_auth_username, is_valid_bcrypt_hash
from app.config import Settings
from app.config_loader import find_env_overridden_fields, migrate_legacy_config_dict
from app.config_models import (
    DEFAULT_AI_ANALYSIS_PROMPT,
    DEFAULT_AI_CONVERSATION_PROMPT,
    LEGACY_DEFAULT_AI_ANALYSIS_PROMPT,
    LEGACY_DEFAULT_AI_CONVERSATION_PROMPT,
    TELEMETRY_SERVICE,
)
from app.routers import settings as settings_router
from app.services.settings_backup import (
    BACKUP_SECRET_PATHS,
    CONFIG_BACKUP_FORMAT,
    CONFIG_BACKUP_FORMAT_VERSION,
    diff_restart_required_fields,
    extract_import_config,
    preserve_installation_and_redacted_secrets,
    validate_and_normalize_imported_settings,
)
from app.utils.diagnostic_redaction import REDACTED_VALUE


def _sample_settings() -> Settings:
    return Settings(frigate={"frigate_url": "http://frigate:5000"})


def test_config_backup_payload_includes_unredacted_config_secrets_and_strips_installation_keys():
    original_mqtt_password = settings_router.settings.frigate.mqtt_password
    original_llm_api_key = settings_router.settings.llm.api_key
    original_install_id = settings_router.settings.telemetry.installation_id
    original_api_key = settings_router.settings.api_key
    try:
        settings_router.settings.frigate.mqtt_password = "mqtt-secret"
        settings_router.settings.llm.api_key = "llm-secret"
        settings_router.settings.telemetry.installation_id = "install-xyz"
        settings_router.settings.api_key = "legacy-api-key"

        payload = settings_router._config_backup_payload()

        assert payload["format"] == CONFIG_BACKUP_FORMAT
        assert payload["format_version"] == CONFIG_BACKUP_FORMAT_VERSION
        assert payload["includes_secrets"] is True
        assert payload["config"]["frigate"]["mqtt_password"] == "mqtt-secret"
        assert payload["config"]["llm"]["api_key"] == "llm-secret"

        # Installation-bound cryptographic keys and host identity must never be exported.
        assert "session_secret" not in payload["config"]["auth"]
        assert "oauth_token_secret" not in payload["config"]["auth"]
        assert "session_version" not in payload["config"]["auth"]
        assert "installation_id" not in payload["config"]["telemetry"]
        assert "api_key" not in payload["config"]
    finally:
        settings_router.settings.frigate.mqtt_password = original_mqtt_password
        settings_router.settings.llm.api_key = original_llm_api_key
        settings_router.settings.telemetry.installation_id = original_install_id
        settings_router.settings.api_key = original_api_key


def test_config_backup_payload_redacts_secrets_when_include_secrets_false():
    snapshot = settings_router.settings.model_copy(deep=True)
    try:
        settings_router.settings.frigate.frigate_auth_token = "frigate-tok"
        settings_router.settings.frigate.mqtt_password = "mqtt-pw"
        settings_router.settings.birdweather.station_token = "bw-tok"
        settings_router.settings.ha_weather.access_token = "ha-tok"
        settings_router.settings.ebird.api_key = "ebird-key"
        settings_router.settings.inaturalist.client_id = "inat-id"
        settings_router.settings.inaturalist.client_secret = "inat-secret"
        settings_router.settings.llm.api_key = "llm-key"
        settings_router.settings.notifications.discord.webhook_url = "https://discord.com/api/webhooks/1/secret"
        settings_router.settings.notifications.pushover.user_key = "po-user"
        settings_router.settings.notifications.pushover.api_token = "po-token"
        settings_router.settings.notifications.telegram.bot_token = "tg-bot"
        settings_router.settings.notifications.telegram.chat_id = "tg-chat"
        settings_router.settings.notifications.email.gmail_client_secret = "gmail-secret"
        settings_router.settings.notifications.email.outlook_client_secret = "outlook-secret"
        settings_router.settings.notifications.email.smtp_password = "smtp-pw"
        settings_router.settings.auth.password_hash = hash_password("SecretPass1")

        payload = settings_router._config_backup_payload(include_secrets=False)
        assert payload["includes_secrets"] is False
        cfg = payload["config"]
        for path in BACKUP_SECRET_PATHS:
            node = cfg
            for part in path:
                node = node[part]
            assert node == REDACTED_VALUE, f"Expected {'.'.join(path)} to be redacted"
    finally:
        for field in Settings.model_fields:
            setattr(settings_router.settings, field, getattr(snapshot, field))


def test_config_backup_import_payload_roundtrip_validates_as_settings():
    payload = settings_router._config_backup_payload()

    config = settings_router._extract_import_config(payload)
    imported = settings_router.AppSettings.model_validate(config)

    assert imported.frigate.frigate_url == settings_router.settings.frigate.frigate_url
    assert "session_secret" not in config["auth"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"format": "other.app.backup", "format_version": 1, "config": {}},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": 0, "config": {}},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": CONFIG_BACKUP_FORMAT_VERSION + 1, "config": {}},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": "1", "config": {}},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": True, "config": {}},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": 1, "config": "not-a-dict"},
        {"format": CONFIG_BACKUP_FORMAT, "format_version": 1, "includes_secrets": "yes", "config": {}},
        {"unrelated": True},
    ],
)
def test_extract_import_config_rejects_bad_envelopes(bad_payload):
    with pytest.raises(HTTPException) as exc_info:
        extract_import_config(bad_payload)
    assert exc_info.value.status_code == 422


def test_preserve_installation_and_redacted_secrets_keeps_host_keys_and_live_secrets():
    current = _sample_settings()
    current.auth.session_secret = "host-session-secret"
    current.auth.oauth_token_secret = "host-oauth-secret"
    current.auth.password_hash = hash_password("HostPass123")
    current.telemetry.installation_id = "host-install-id"
    current.api_key = "host-env-api-key"
    current.frigate.mqtt_password = "live-mqtt-password"
    current.llm.api_key = "live-llm-key"
    current.notifications.discord.webhook_url = "https://discord.com/api/webhooks/1/live"

    imported = _sample_settings()
    imported.auth.session_secret = "other-host-secret"
    imported.auth.oauth_token_secret = "other-oauth-secret"
    imported.auth.password_hash = REDACTED_VALUE
    imported.telemetry.installation_id = "other-install-id"
    imported.api_key = "injected-api-key"
    imported.frigate.mqtt_password = REDACTED_VALUE
    imported.llm.api_key = None
    imported.notifications.discord.webhook_url = ""

    current.auth.session_version = 4
    imported.auth.session_version = 0
    preserve_installation_and_redacted_secrets(imported, current, includes_secrets=False)

    assert imported.auth.session_secret == "host-session-secret"
    assert imported.auth.oauth_token_secret == "host-oauth-secret"
    assert imported.auth.session_version == 4
    assert imported.auth.password_hash == current.auth.password_hash
    assert imported.telemetry.installation_id == "host-install-id"
    assert imported.api_key == "host-env-api-key"
    assert imported.frigate.mqtt_password == "live-mqtt-password"
    assert imported.llm.api_key == "live-llm-key"
    assert imported.notifications.discord.webhook_url == "https://discord.com/api/webhooks/1/live"


def test_bcrypt_and_username_validation_helpers():
    import bcrypt

    real_hash = hash_password("StrongPass123")
    valid_2a = "$2a$12$" + "a" * 21 + "." + "a" * 31
    valid_2y = "$2y$10$" + "b" * 21 + "O" + "b" * 31
    assert is_valid_bcrypt_hash(real_hash) is True
    assert is_valid_bcrypt_hash(valid_2a) is True
    assert is_valid_bcrypt_hash(valid_2y) is True
    # Confirm bcrypt.checkpw accepts our synthetic valid salts without ValueError.
    assert bcrypt.checkpw(b"probe", valid_2a.encode("utf-8")) is False
    # 22nd salt character outside [.Oeu] is rejected by bcrypt.checkpw and must be rejected here.
    assert is_valid_bcrypt_hash("$2a$12$" + "a" * 53) is False
    assert is_valid_bcrypt_hash("$2y$10$" + "b" * 53) is False
    assert is_valid_bcrypt_hash(REDACTED_VALUE) is False
    assert is_valid_bcrypt_hash("plaintext-password") is False
    assert is_valid_bcrypt_hash("$2b$12$too-short") is False
    assert is_valid_bcrypt_hash(None) is False

    assert is_valid_auth_username("owner_1.test-ok") is True
    assert is_valid_auth_username("bad user!") is False
    assert is_valid_auth_username("") is False
    assert is_valid_auth_username("a" * 51) is False


def test_validate_imported_settings_rejects_invalid_auth_urls_enums_and_ranges():
    valid_hash = hash_password("StrongPass123")

    def _validate(mutate, raw_override=None):
        candidate = _sample_settings()
        mutate(candidate)
        raw = candidate.model_dump(mode="json")
        if raw_override:
            for section, values in raw_override.items():
                raw.setdefault(section, {}).update(values)
        return validate_and_normalize_imported_settings(
            candidate,
            raw,
            requested_model_id=candidate.classification.model,
            effective_active_model_id=candidate.classification.model,
            is_retired_model_fn=lambda m: m == "moganet_s_eu_common",
            get_registry_model_meta_fn=lambda m: (
                {"id": m, "artifact_kind": "classifier"} if m in {"small_birds", "convnext_large_inat21"} else None
            ),
        )

    # Corrupted bcrypt hash when auth enabled -> 422
    with pytest.raises(HTTPException) as exc:
        _validate(lambda s: (setattr(s.auth, "enabled", True), setattr(s.auth, "password_hash", "not-bcrypt")))
    assert exc.value.status_code == 422

    # Corrupted bcrypt hash or bad username even when auth disabled -> 422 (prevents delayed lockout)
    with pytest.raises(HTTPException) as exc:
        _validate(lambda s: (setattr(s.auth, "enabled", False), setattr(s.auth, "password_hash", "corrupted")))
    assert exc.value.status_code == 422

    with pytest.raises(HTTPException) as exc:
        _validate(lambda s: (setattr(s.auth, "enabled", False), setattr(s.auth, "username", "bad user!")))
    assert exc.value.status_code == 422

    # Empty password_hash when auth disabled normalizes to None
    disabled_empty_hash = _sample_settings()
    disabled_empty_hash.auth.enabled = False
    disabled_empty_hash.auth.password_hash = ""
    validate_and_normalize_imported_settings(
        disabled_empty_hash,
        disabled_empty_hash.model_dump(mode="json"),
        requested_model_id=disabled_empty_hash.classification.model,
        effective_active_model_id=disabled_empty_hash.classification.model,
    )
    assert disabled_empty_hash.auth.password_hash is None

    # Invalid username when auth enabled -> 422
    with pytest.raises(HTTPException) as exc:
        _validate(
            lambda s: (
                setattr(s.auth, "enabled", True),
                setattr(s.auth, "password_hash", valid_hash),
                setattr(s.auth, "username", "bad name!"),
            )
        )
    assert exc.value.status_code == 422

    # Invalid URLs and embedded credentials in birdnet_url -> 422
    for mutator in [
        lambda s: setattr(s.frigate, "frigate_url", "ftp://frigate:5000"),
        lambda s: setattr(s.frigate, "frigate_external_url", "javascript:alert(1)"),
        lambda s: setattr(s.frigate, "birdnet_url", "http://user:pass@birdnet:8080"),
        lambda s: setattr(s.frigate, "birdnet_external_url", "birdnet.local"),
        lambda s: setattr(s.notifications, "instance_url", "not-a-url"),
        lambda s: setattr(s.notifications.email, "dashboard_url", "ftp://dash"),
        lambda s: setattr(s.frigate, "refill_topic", "yawamf/+/refill"),
        lambda s: setattr(s.frigate, "refill_topic", "frigate/events"),
        lambda s: setattr(s.frigate, "mqtt_port", 70000),
        lambda s: setattr(s.classification, "threshold", 1.5),
        lambda s: setattr(s.classification, "video_classification_delay", -1),
        lambda s: setattr(s.classification, "video_classification_max_retries", -2),
        lambda s: setattr(s.notifications, "mode", "turbo"),
        lambda s: setattr(s.enrichment, "mode", "bogus"),
        lambda s: setattr(s, "date_format", "dd-mm-yyyy"),
        lambda s: setattr(s, "time_format", "military"),
        lambda s: setattr(s.classification, "secondary_model_id", "moganet_s_eu_common"),
        lambda s: setattr(s.classification, "secondary_model_id", "unknown_model"),
        lambda s: (
            setattr(s.classification, "model", "small_birds"),
            setattr(s.classification, "secondary_model_id", "small_birds"),
        ),
    ]:
        with pytest.raises(HTTPException) as exc:
            _validate(mutator)
        assert exc.value.status_code == 422

    # Unknown raw inference_provider -> 422
    with pytest.raises(HTTPException) as exc:
        _validate(lambda _s: None, raw_override={"classification": {"inference_provider": "tpu_v9"}})
    assert exc.value.status_code == 422

    # Normalization: garden_motion_cameras subset, channel dedupe, camera map cleanup.
    candidate = _sample_settings()
    candidate.frigate.garden_cameras = ["yard"]
    candidate.frigate.garden_motion_cameras = ["yard", "not_a_garden_cam"]
    candidate.frigate.garden_notification_channels = ["discord", "discord", "telegram"]
    candidate.frigate.camera_audio_mapping = {" front ": "mic1; mic2, ", " ": "ignored"}
    candidate.frigate.camera_roles = {" cam1 ": "feeder", " nest_cam ": "nest"}
    warnings = validate_and_normalize_imported_settings(
        candidate,
        candidate.model_dump(mode="json"),
        requested_model_id=candidate.classification.model,
        effective_active_model_id=candidate.classification.model,
        is_retired_model_fn=lambda _m: False,
        get_registry_model_meta_fn=lambda _m: None,
    )
    assert warnings == []
    assert candidate.frigate.garden_motion_cameras == ["yard"]
    assert candidate.frigate.garden_notification_channels == ["discord", "telegram"]
    assert candidate.frigate.camera_audio_mapping == {"front": "mic1, mic2"}
    assert candidate.frigate.camera_roles == {"nest_cam": "nest"}


def test_migrate_legacy_config_dict_upgrades_pre_migration_backups():
    legacy = {
        "frigate": {"frigate_url": "http://frigate:5000", "recording_clip_enabled": True},
        "media_cache": {"enabled": False, "high_quality_event_snapshots": True},
        "classification": {"use_cuda": True},
        "notifications": {"filters": {"species_whitelist": ["Blue Tit"]}},
        "telemetry": {
            "url": "https://yawamf-telemetry.ya-wamf.workers.dev/heartbeat",
            "health_url": "https://yawamf-telemetry.ya-wamf.workers.dev/health-issues",
        },
        "appearance": {"color_theme": "default"},
        "species_info_source": "inat",
        "llm": {
            "analysis_prompt_template": LEGACY_DEFAULT_AI_ANALYSIS_PROMPT,
            "conversation_prompt_template": LEGACY_DEFAULT_AI_CONVERSATION_PROMPT,
        },
    }

    migrate_legacy_config_dict(legacy)
    validated = Settings.model_validate(legacy)

    assert validated.notifications.filters.species_mode == "whitelist"
    assert validated.auth.initial_setup_complete is True
    assert validated.telemetry.url == f"{TELEMETRY_SERVICE}/heartbeat"
    assert validated.telemetry.health_url == f"{TELEMETRY_SERVICE}/health-issues"
    assert validated.classification.inference_provider == "cuda"
    assert validated.appearance.color_theme == "bluetit"
    assert validated.appearance.color_theme_default_migrated is True
    assert validated.enrichment.summary_source == "inaturalist"
    assert validated.llm.analysis_prompt_template == DEFAULT_AI_ANALYSIS_PROMPT
    assert validated.llm.conversation_prompt_template == DEFAULT_AI_CONVERSATION_PROMPT
    assert validated.media_cache.high_quality_event_snapshots is False
    assert validated.frigate.recording_clip_enabled is False


def test_migrate_legacy_config_dict_preserves_malformed_sections_for_validation():
    malformed = {
        "auth": None,
        "appearance": "corrupted",
        "frigate": "corrupted",
        "media_cache": {"enabled": False},
        "telemetry": {"url": 123},
    }

    migrate_legacy_config_dict(malformed)

    assert malformed["auth"] is None
    assert malformed["appearance"] == "corrupted"
    assert malformed["frigate"] == "corrupted"
    assert malformed["telemetry"]["url"] == 123


def test_find_env_overridden_fields_and_restart_required_diff():
    config = _sample_settings().model_dump(mode="json")
    overridden = find_env_overridden_fields(
        config,
        environ={
            "FRIGATE__FRIGATE_URL": "http://env-frigate:5000",
            "CLASSIFICATION__INFERENCE_PROVIDER": "cpu",
            "NOTIFICATIONS__DISCORD__WEBHOOK_URL": "https://discord.com/api/webhooks/env/1",
            "DISPLAY__DATE_FORMAT": "ymd",
        },
    )
    assert overridden == [
        "classification.inference_provider",
        "date_format",
        "frigate.frigate_url",
        "notifications.discord.webhook_url",
    ]

    before = _sample_settings()
    after = _sample_settings()
    after.system.trusted_proxy_hosts = ["10.0.0.1"]
    after.classification.live_event_stale_drop_seconds = 60.0
    assert diff_restart_required_fields(before, after) == [
        "classification.live_event_stale_drop_seconds",
        "system.trusted_proxy_hosts",
    ]
