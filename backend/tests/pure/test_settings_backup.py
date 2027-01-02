import json
from pathlib import Path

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
    BlockedSpeciesEntry,
)
from app.routers import settings as settings_router
from app.services.settings_backup import (
    CONFIG_BACKUP_FORMAT,
    CONFIG_BACKUP_FORMAT_VERSION,
    diff_restart_required_fields,
    extract_import_config,
    OWN_INSTALL_PATHS,
    SIGN_IN_TURNED_OFF_WARNING,
    build_config_backup_payload,
    import_consequences,
    keep_installation_bound_keys,
    preferences_only,
    with_own_install_settings,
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


# Every text, list, map or coordinate a shared file may carry, each checked by hand for anything that
# names a person, place, address or credential. A new setting fails the test below until it is either
# added here or to OWN_INSTALL_PATHS.
SHAREABLE_PATHS = {
    "frigate": "ingest_labels classification_image_source garden_labels garden_notification_channels "
    "garden_domestic_birds",
    "classification": "model secondary_model_id bird_crop_detector_tier bird_crop_accurate_detector "
    "bird_crop_inference_provider bird_crop_source_priority blocked_labels blocked_species held_species unknown_bird_labels "
    "range_filter_region_level inference_provider image_execution_mode live_worker_count background_worker_count "
    "ai_pricing_json bird_model_region_override crop_model_overrides crop_source_overrides wildlife_model "
    "wildlife_labels",
    "maintenance": "per_kind_capacity frigate_missing_behavior media_integrity_scan_media auto_analyze_unknowns_time",
    "media_cache": "bird_scan_mode",
    "location": "weather_unit_system",
    "ebird": "locale",
    "enrichment": "mode single_provider summary_source taxonomy_source sightings_source seasonality_source "
    "rarity_source links_sources",
    "llm": "analysis_prompt_template conversation_prompt_template chart_prompt_template",
    "notifications": "notification_language link_target mode",
    "notifications.filters": "species_mode species_whitelist species_whitelist_structured species_blacklist_structured",
    "appearance": "explorer_view font_theme color_theme",
    "": "species_info_source date_format time_format",
}


def _shared_config(source: Settings) -> dict:
    return build_config_backup_payload(source, config_path=Path("/config/config.json"), include_secrets=False)


def _leaves(node: dict, prefix: tuple[str, ...] = ()):
    for key, value in node.items():
        if isinstance(value, dict) and value and not (prefix + (key,))[-1].endswith(("_overrides", "_capacity")):
            yield from _leaves(value, prefix + (key,))
        else:
            yield prefix + (key,), value


def test_a_backup_without_secrets_carries_only_settings_reviewed_as_shareable():
    reviewed = {
        tuple(filter(None, section.split("."))) + (name,)
        for section, names in SHAREABLE_PATHS.items()
        for name in names.split()
    }
    shared = _shared_config(_sample_settings())["config"]
    carried = {path for path, value in _leaves(shared) if not isinstance(value, (bool, int, float))}

    assert carried == reviewed


def test_a_backup_without_secrets_never_contains_addresses_people_places_or_credentials():
    source = _sample_settings()
    private = {
        "http://admin:hunter2@frigate.lan:5000": lambda v: setattr(source.frigate, "frigate_url", v),
        "http://u:pw2@ha.lan:8123": lambda v: setattr(source.ha_weather, "base_url", v),
        "broker.lan": lambda v: setattr(source.frigate, "mqtt_server", v),
        "childs-bedroom": lambda v: setattr(source.frigate, "camera", [v]),
        "nursery-microphone": lambda v: setattr(source.frigate, "camera_audio_mapping", {"cam": v}),
        "51.50123": lambda v: setattr(source.location, "latitude", float(v)),
        "-0.14189": lambda v: setattr(source.inaturalist, "default_longitude", float(v)),
        "owner@example.org": lambda v: setattr(source.notifications.email, "to_email", v),
        "smtp.example.org": lambda v: setattr(source.notifications.email, "smtp_host", v),
        "https://birds.example.org": lambda v: setattr(source.public_access, "external_base_url", v),
        "llm-key": lambda v: setattr(source.llm, "api_key", v),
        "ebird-key": lambda v: setattr(source.ebird, "api_key", v),
        "bot-token": lambda v: setattr(source.notifications.telegram, "bot_token", v),
        "owner-name": lambda v: setattr(source.auth, "username", v),
    }
    for value, assign in private.items():
        assign(value)

    text = json.dumps(_shared_config(source))

    assert [value for value in private if value in text] == []


def test_preferences_take_the_files_values_and_everything_else_stays_this_installs_own():
    current = _sample_settings()
    current.frigate.frigate_auth_token = "live-token"
    current.auth.enabled = True
    current.auth.password_hash = hash_password("HostPass123")
    template = _sample_settings()
    template.frigate.frigate_url = "http://other.example"
    template.auth.enabled = False
    template.llm.provider = "openrouter"
    template.public_access.enabled = True
    template.classification.threshold = 0.55

    config = with_own_install_settings(preferences_only(template.model_dump(mode="json")), current)
    imported = Settings.model_validate(config)

    assert imported.classification.threshold == 0.55
    for path in OWN_INSTALL_PATHS:
        ours, theirs = current, imported
        for segment in path:
            ours, theirs = getattr(ours, segment), getattr(theirs, segment)
        assert theirs == ours, ".".join(path)


@pytest.mark.parametrize("enveloped", [True, False])
def test_a_file_with_redacted_values_is_never_treated_as_a_full_backup(enveloped):
    config = _sample_settings().model_dump(mode="json")
    config["frigate"]["mqtt_password"] = REDACTED_VALUE
    payload = {"format": CONFIG_BACKUP_FORMAT, "includes_secrets": True, "config": config} if enveloped else config

    assert extract_import_config(payload)[1] is False


@pytest.mark.parametrize(
    ("before", "after", "warned"), [(0, 30, True), (90, 30, True), (30, 90, False), (30, 0, False), (30, 30, False)]
)
def test_import_says_when_it_shortens_how_long_history_is_kept(before, after, warned):
    current, imported = _sample_settings(), _sample_settings()
    current.maintenance.retention_days, imported.maintenance.retention_days = before, after

    notes = import_consequences(current, imported)

    assert bool(notes) is warned
    if warned:
        assert f"{after} days" in notes[0] and "permanently deletes" in notes[0]


def test_import_says_when_it_turns_sign_in_off():
    current, imported = _sample_settings(), _sample_settings()
    current.auth.enabled = True

    assert import_consequences(current, imported) == [SIGN_IN_TURNED_OFF_WARNING]


def test_config_backup_import_payload_roundtrip_validates_as_settings():
    payload = settings_router._config_backup_payload()

    config = settings_router._extract_import_config(payload)
    imported = settings_router.AppSettings.model_validate(config)

    assert imported.frigate.frigate_url == settings_router.settings.frigate.frigate_url
    assert "session_secret" not in config["auth"]


@pytest.mark.parametrize("include_secrets", [True, False])
def test_a_backup_carries_the_species_held_for_review_to_the_install_that_imports_it(include_secrets):
    source = _sample_settings()
    source.classification.held_species = [
        BlockedSpeciesEntry(scientific_name="Haemorhous purpureus", common_name="Purple Finch", taxa_id=199841)
    ]
    source.classification.notify_on_held_species = True
    payload = json.loads(
        json.dumps(
            build_config_backup_payload(
                source, config_path=Path("/config/config.json"), include_secrets=include_secrets
            )
        )
    )

    config, _full = extract_import_config(payload)
    imported = Settings.model_validate(with_own_install_settings(config, _sample_settings()))

    assert [entry.scientific_name for entry in imported.classification.held_species] == ["Haemorhous purpureus"]
    assert imported.classification.held_species[0].taxa_id == 199841
    assert imported.classification.notify_on_held_species is True


def test_a_backup_from_before_species_could_be_held_still_imports():
    payload = build_config_backup_payload(_sample_settings(), config_path=Path("/config/config.json"))
    del payload["config"]["classification"]["held_species"]
    del payload["config"]["classification"]["notify_on_held_species"]

    config, _full = extract_import_config(payload)
    imported = Settings.model_validate(config)

    assert imported.classification.held_species == []
    assert imported.classification.notify_on_held_species is False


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


def test_installation_bound_keys_survive_any_import():
    current = _sample_settings()
    current.auth.session_secret = "host-session-secret"
    current.auth.oauth_token_secret = "host-oauth-secret"
    current.auth.session_version = 4
    current.telemetry.installation_id = "host-install-id"
    current.api_key = "host-env-api-key"
    imported = _sample_settings()
    imported.auth.session_secret = "other-host-secret"
    imported.auth.oauth_token_secret = "other-oauth-secret"
    imported.telemetry.installation_id = "other-install-id"
    imported.api_key = "injected-api-key"

    keep_installation_bound_keys(imported, current)

    assert imported.auth.session_secret == "host-session-secret"
    assert imported.auth.oauth_token_secret == "host-oauth-secret"
    assert imported.auth.session_version == 4
    assert imported.telemetry.installation_id == "host-install-id"
    assert imported.api_key == "host-env-api-key"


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


def test_preferences_only_import_does_not_fail_on_existing_incomplete_oidc():
    candidate = _sample_settings()
    candidate.auth.enabled = True
    candidate.auth.password_hash = hash_password("StrongPass123")
    candidate.auth.sso_oidc_enabled = True
    candidate.auth.sso_oidc_issuer_url = None
    candidate.auth.sso_oidc_client_id = None
    candidate.auth.sso_oidc_allowed_identities = []
    candidate.notifications.instance_url = None
    candidate.public_access.external_base_url = None
    raw = candidate.model_dump(mode="json")

    # Full backup (preserve_existing_auth=False) MUST fail closed with 422.
    with pytest.raises(HTTPException) as exc:
        validate_and_normalize_imported_settings(
            candidate,
            raw,
            requested_model_id=candidate.classification.model,
            effective_active_model_id=candidate.classification.model,
        )
    assert exc.value.status_code == 422

    # Preferences-only backup (preserve_existing_auth=True) preserves existing auth without failing 422.
    warnings = validate_and_normalize_imported_settings(
        candidate,
        raw,
        requested_model_id=candidate.classification.model,
        effective_active_model_id=candidate.classification.model,
        preserve_existing_auth=True,
    )
    assert warnings == []


def test_preferences_only_import_skips_malformed_host_auth_while_full_import_rejects_it():
    candidate = _sample_settings()
    candidate.auth.recovery_email = "not-an-email"
    candidate.auth.sso_oidc_issuer_url = "http://169.254.169.254/latest"
    candidate.auth.sso_oidc_scopes = "email"
    candidate.auth.sso_oidc_group_claim = "email"
    candidate.public_access.external_base_url = "https://user:pass@feeder.example.com?a=1"
    raw = candidate.model_dump(mode="json")

    with pytest.raises(HTTPException) as exc:
        validate_and_normalize_imported_settings(
            candidate.model_copy(deep=True),
            raw,
            requested_model_id=candidate.classification.model,
            effective_active_model_id=candidate.classification.model,
            preserve_existing_auth=False,
        )
    assert exc.value.status_code == 422

    warnings = validate_and_normalize_imported_settings(
        candidate.model_copy(deep=True),
        raw,
        requested_model_id=candidate.classification.model,
        effective_active_model_id=candidate.classification.model,
        preserve_existing_auth=True,
    )
    assert warnings == []
