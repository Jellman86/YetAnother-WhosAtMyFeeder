import { SETTINGS_SECTION_ORDER, settingsSectionOfPart, type SettingsPart, type SettingsSection } from './settings-route';
import { settingsMoreId } from './settings-more';

/**
 * Where each saved setting lives in Settings: the part that shows it, and so the section. The save
 * model uses it to name the sections that hold unsaved changes, and to send a rejected value back
 * to the field that shows it.
 *
 * A field is matched exactly first, then by its longest matching prefix, so a whole family such as
 * `notifications_` has one home and an exception can still be named.
 */
const EXACT_FIELD_PARTS: Readonly<Record<string, SettingsPart>> = {
    // Units are how numbers read, set in Display with the rest of how YA-WAMF looks.
    location_weather_unit_system: 'appearance',
    frigate_url: 'connection',
    frigate_ingest_labels: 'connection',
    frigate_external_url: 'connection',
    refill_topic: 'connection',
    cameras: 'connection',
    camera_roles: 'connection',
    garden_cameras: 'connection',
    garden_motion_cameras: 'connection',
    // Garden's naming threshold sits in the naming card, beside the birds' one.
    garden_automatic_naming: 'detection',
    garden_naming_threshold: 'detection',
    // Garden's alerts send through the bird alert channels, so they are set in Notifications.
    garden_notifications_enabled: 'garden-alerts',
    garden_notifications_use_bird_channels: 'garden-alerts',
    garden_notification_channels: 'garden-alerts',
    garden_notifications_include_photo: 'garden-alerts',
    nest_dedupe_minutes: 'connection',
    classification_image_source: 'connection',
    recording_frame_delay_seconds: 'connection',
    clips_enabled: 'connection',
    frigate_missing_behavior: 'data',
    retention_days: 'data',
    auto_analyze_unknowns: 'maintenance',
    auto_analyze_unknowns_time: 'maintenance',
    classification_threshold: 'detection',
    classification_min_confidence: 'detection',
    live_worker_count: 'models',
    background_worker_count: 'models',
    trust_frigate_sublabel: 'detection',
    write_frigate_sublabel: 'detection',
    personalized_rerank_enabled: 'detection',
    // How captures become visits sits beside the naming threshold.
    visit_gap_seconds: 'detection',
    auto_video_classification: 'detection',
    image_execution_mode: 'models',
    inference_provider: 'models',
    secondary_model_id: 'models',
    secondary_model_idle_unload_seconds: 'models',
    blocked_labels: 'detection',
    blocked_species: 'detection',
    held_species: 'detection',
    notify_on_held_species: 'detection',
    camera_audio_mapping: 'birdnet',
    trusted_proxy_hosts: 'security',
    notification_language: 'rules',
    strict_non_finite_output: 'models',
    beta_garden_animals: 'beta',
    display_common_names: 'appearance',
    scientific_name_primary: 'appearance',
    date_format: 'appearance',
    time_format: 'appearance'
};

const PREFIX_FIELD_PARTS: ReadonlyArray<readonly [string, SettingsPart]> = [
    ['mqtt_', 'connection'],
    ['recording_clip_', 'connection'],
    // What leaves this install is set beside who can open it, in Access & privacy.
    ['telemetry_', 'telemetry'],
    ['video_classification_', 'detection'],
    ['range_filter_', 'detection'],
    ['bird_model_region_', 'models'],
    ['bird_crop_', 'models'],
    // When to notify; each channel's own settings are in Channels.
    ['notifications_', 'rules'],
    ['notifications_discord_', 'channels'],
    ['notifications_pushover_', 'channels'],
    ['notifications_telegram_', 'channels'],
    ['notifications_email_', 'channels'],
    ['garden_', 'beta'],
    ['birdnet_', 'birdnet'],
    ['audio_', 'birdnet'],
    ['birdweather_', 'networks'],
    ['ha_weather_', 'weather'],
    ['ebird_', 'networks'],
    ['inaturalist_', 'networks'],
    // The feeder's location is on the first screen of Cameras & connection, never under More options.
    ['location_', 'location'],
    ['enrichment_', 'enrichment'],
    ['llm_', 'ai'],
    ['ai_', 'ai'],
    ['auth_', 'security'],
    ['public_access_', 'security'],
    ['media_cache_', 'data'],
    ['maintenance_', 'maintenance'],
    ['auto_purge_', 'data'],
    ['appearance_', 'appearance'],
    ['accessibility_', 'accessibility']
];

/** The part that shows a saved setting, or null for a field Settings does not show. */
export function settingsFieldPart(field: string): SettingsPart | null {
    const exact = EXACT_FIELD_PARTS[field];
    if (exact) return exact;
    let best: readonly [string, SettingsPart] | null = null;
    for (const entry of PREFIX_FIELD_PARTS) {
        if (field.startsWith(entry[0]) && (!best || entry[0].length > best[0].length)) best = entry;
    }
    return best ? best[1] : null;
}

/** The section that shows a saved setting, or null for a field Settings does not show. */
export function settingsFieldSection(field: string): SettingsSection | null {
    const part = settingsFieldPart(field);
    return part ? settingsSectionOfPart(part) : null;
}

export interface UnsavedSummary {
    /** How many saved settings the draft would change. */
    count: number;
    /** The sections holding those changes, in navigation order. */
    sections: SettingsSection[];
}

/** Summarises changed settings, given by field name, as a count and the sections that hold them. */
export function summarizeUnsaved(changedFields: readonly string[]): UnsavedSummary {
    const fields = [...new Set(changedFields)];
    const owners = new Set(fields.map(settingsFieldSection).filter((section): section is SettingsSection => section !== null));
    return {
        count: fields.length,
        sections: SETTINGS_SECTION_ORDER.filter((section) => owners.has(section))
    };
}

/** A draft value beside the value saved for the same field. */
export interface FieldComparison {
    field: string;
    draft: unknown;
    saved: unknown;
}

/** The fields whose draft differs from what is saved. Lists and objects compare by content. */
export function changedFields(comparisons: readonly FieldComparison[]): string[] {
    return comparisons
        .filter(({ draft, saved }) => (typeof draft === 'object' || typeof saved === 'object'
            ? JSON.stringify(draft) !== JSON.stringify(saved)
            : draft !== saved))
        .map(({ field }) => field);
}

/** The label a field shows under, and the input that holds it, for pointing at a refused value. */
export interface SettingsFieldPlace {
    labelKey: string;
    inputId: string;
    /** Closable sections, outermost first, that must open to show the input. */
    disclosures?: readonly string[];
}

// Cameras & connection's More options, which holds the Frigate details.
const CAMERAS_MORE = settingsMoreId('cameras');
// Identifying birds' More options: blocked species, the range filter, video checks, hardware and Beta.
const IDENTIFICATION_MORE = settingsMoreId('identification');
// Notifications' More options: the cooldown, language, link and species filter.
const NOTIFICATIONS_MORE = settingsMoreId('notifications');
// Storage & upkeep's More options: what happens when Frigate loses a visit, and the upkeep jobs.
const STORAGE_MORE = settingsMoreId('storage');

const FIELD_PLACES: Readonly<Record<string, SettingsFieldPlace>> = {
    frigate_url: { labelKey: 'settings.frigate.url', inputId: 'frigate-url' },
    frigate_ingest_labels: { labelKey: 'settings.frigate.ingest_labels', inputId: 'frigate-ingest-labels', disclosures: [CAMERAS_MORE] },
    frigate_external_url: { labelKey: 'settings.frigate.external_url', inputId: 'frigate-external-url', disclosures: [CAMERAS_MORE] },
    mqtt_server: { labelKey: 'settings.frigate.mqtt_broker', inputId: 'mqtt-server' },
    mqtt_port: { labelKey: 'settings.frigate.mqtt_port', inputId: 'mqtt-port' },
    mqtt_username: { labelKey: 'settings.frigate.mqtt_user', inputId: 'mqtt-username' },
    refill_topic: { labelKey: 'settings.connection.refill_topic', inputId: 'refill-topic', disclosures: [CAMERAS_MORE] },
    recording_frame_delay_seconds: { labelKey: 'settings.frigate.recording_frame_delay', inputId: 'recording-frame-delay', disclosures: [CAMERAS_MORE] },
    recording_clip_before_seconds: { labelKey: 'settings.frigate.full_visit_before', inputId: 'recording-clip-before', disclosures: [CAMERAS_MORE, 'connection-full-visit'] },
    recording_clip_after_seconds: { labelKey: 'settings.frigate.full_visit_after', inputId: 'recording-clip-after', disclosures: [CAMERAS_MORE, 'connection-full-visit'] },
    video_classification_delay: { labelKey: 'settings.detection.video_delay', inputId: 'video-delay', disclosures: [IDENTIFICATION_MORE, 'detection-frigate-video'] },
    video_classification_max_retries: { labelKey: 'settings.detection.video_retries', inputId: 'video-retries', disclosures: [IDENTIFICATION_MORE, 'detection-frigate-video'] },
    video_classification_frames: { labelKey: 'settings.detection.video_frames', inputId: 'video-frames', disclosures: [IDENTIFICATION_MORE, 'detection-frigate-video'] },
    visit_gap_seconds: { labelKey: 'settings.visit_gap.label', inputId: 'visit-gap-seconds' },
    media_cache_max_size_mb: { labelKey: 'settings.data.storage_limit', inputId: 'cache-max-size-gb' },
    maintenance_max_concurrent: { labelKey: 'settings.data.maintenance_max_concurrent', inputId: 'maintenance-max-concurrent', disclosures: [STORAGE_MORE] },
    auto_analyze_unknowns_time: { labelKey: 'settings.data.auto_analyze_time', inputId: 'auto-analyze-time', disclosures: [STORAGE_MORE] },
    garden_labels: { labelKey: 'garden.labels', inputId: 'garden-labels', disclosures: [IDENTIFICATION_MORE, 'garden-section-cameras'] },
    garden_motion_confidence: { labelKey: 'garden.confidence', inputId: 'garden-motion-confidence', disclosures: [IDENTIFICATION_MORE, 'garden-section-cameras'] },
    garden_naming_threshold: { labelKey: 'settings.beta.garden_naming_threshold', inputId: 'garden-naming-threshold' },
    birdnet_url: { labelKey: 'settings.integrations.birdnet.internal_url_label', inputId: 'birdnet-url' },
    birdnet_external_url: { labelKey: 'settings.integrations.birdnet.external_url_label', inputId: 'birdnet-external-url' },
    audio_topic: { labelKey: 'settings.integrations.birdnet.mqtt_topic', inputId: 'audio-topic' },
    audio_buffer_hours: { labelKey: 'settings.integrations.birdnet.audio_buffer_hours', inputId: 'audio-buffer', disclosures: ['integrations-birdnet-advanced'] },
    audio_correlation_window_seconds: { labelKey: 'settings.integrations.birdnet.match_window_seconds', inputId: 'correlation-window', disclosures: ['integrations-birdnet-advanced'] },
    inaturalist_default_latitude: { labelKey: 'settings.integrations.inaturalist.default_latitude', inputId: 'inat-lat', disclosures: ['integrations-inat-advanced'] },
    inaturalist_default_longitude: { labelKey: 'settings.integrations.inaturalist.default_longitude', inputId: 'inat-lon', disclosures: ['integrations-inat-advanced'] },
    inaturalist_default_place_guess: { labelKey: 'settings.integrations.inaturalist.default_place_guess', inputId: 'inat-place', disclosures: ['integrations-inat-advanced'] },
    ebird_default_radius_km: { labelKey: 'settings.integrations.ebird.radius', inputId: 'ebird-radius', disclosures: ['integrations-ebird-advanced'] },
    ebird_default_days_back: { labelKey: 'settings.integrations.ebird.days_back', inputId: 'ebird-days', disclosures: ['integrations-ebird-advanced'] },
    ebird_max_results: { labelKey: 'settings.integrations.ebird.max_results', inputId: 'ebird-max-results', disclosures: ['integrations-ebird-advanced'] },
    ebird_locale: { labelKey: 'settings.integrations.ebird.locale', inputId: 'ebird-locale', disclosures: ['integrations-ebird-advanced'] },
    ha_weather_base_url: { labelKey: 'settings.integrations.ha_weather.base_url', inputId: 'ha-weather-url' },
    ha_weather_entity: { labelKey: 'settings.integrations.ha_weather.entity', inputId: 'ha-weather-entity' },
    ha_weather_illuminance_entity: { labelKey: 'settings.integrations.ha_weather.illuminance', inputId: 'ha-weather-illuminance' },
    location_latitude: { labelKey: 'settings.location.latitude', inputId: 'location-lat' },
    location_longitude: { labelKey: 'settings.location.longitude', inputId: 'location-lon' },
    auth_username: { labelKey: 'settings.auth.username', inputId: 'auth-username' },
    auth_password: { labelKey: 'settings.auth.password', inputId: 'auth-password' },
    auth_recovery_email: { labelKey: 'settings.auth.recovery_email', inputId: 'auth-recovery-email' },
    auth_sso_google_enabled: { labelKey: 'settings.auth.sso_google_enabled', inputId: 'auth-sso-google-enabled', disclosures: ['auth-sso'] },
    auth_sso_google_client_id: { labelKey: 'settings.auth.sso_google_client_id', inputId: 'auth-sso-google-client-id', disclosures: ['auth-sso'] },
    auth_sso_google_client_secret: { labelKey: 'settings.auth.sso_google_client_secret', inputId: 'auth-sso-google-client-secret', disclosures: ['auth-sso'] },
    auth_sso_google_allowed_identities: { labelKey: 'settings.auth.sso_google_allowed', inputId: 'auth-sso-google-allowed', disclosures: ['auth-sso'] },
    auth_sso_github_enabled: { labelKey: 'settings.auth.sso_github_enabled', inputId: 'auth-sso-github-enabled', disclosures: ['auth-sso'] },
    auth_sso_github_client_id: { labelKey: 'settings.auth.sso_github_client_id', inputId: 'auth-sso-github-client-id', disclosures: ['auth-sso'] },
    auth_sso_github_client_secret: { labelKey: 'settings.auth.sso_github_client_secret', inputId: 'auth-sso-github-client-secret', disclosures: ['auth-sso'] },
    auth_sso_github_allowed_identities: { labelKey: 'settings.auth.sso_github_allowed', inputId: 'auth-sso-github-allowed', disclosures: ['auth-sso'] },
    auth_sso_oidc_enabled: { labelKey: 'settings.auth.sso_oidc_enabled', inputId: 'auth-sso-oidc-enabled', disclosures: ['auth-sso'] },
    auth_sso_oidc_display_name: { labelKey: 'settings.auth.sso_oidc_display_name', inputId: 'auth-sso-oidc-display-name', disclosures: ['auth-sso'] },
    auth_sso_oidc_issuer_url: { labelKey: 'settings.auth.sso_oidc_issuer_url', inputId: 'auth-sso-oidc-issuer-url', disclosures: ['auth-sso'] },
    auth_sso_oidc_client_id: { labelKey: 'settings.auth.sso_oidc_client_id', inputId: 'auth-sso-oidc-client-id', disclosures: ['auth-sso'] },
    auth_sso_oidc_client_secret: { labelKey: 'settings.auth.sso_oidc_client_secret', inputId: 'auth-sso-oidc-client-secret', disclosures: ['auth-sso'] },
    auth_sso_oidc_scopes: { labelKey: 'settings.auth.sso_oidc_scopes', inputId: 'auth-sso-oidc-scopes', disclosures: ['auth-sso'] },
    auth_sso_oidc_group_claim: { labelKey: 'settings.auth.sso_oidc_group_claim', inputId: 'auth-sso-oidc-group-claim', disclosures: ['auth-sso'] },
    auth_sso_oidc_allowed_identities: { labelKey: 'settings.auth.sso_oidc_allowed', inputId: 'auth-sso-oidc-allowed', disclosures: ['auth-sso'] },
    auth_session_expiry_hours: { labelKey: 'settings.auth.session_expiry', inputId: 'auth-expiry', disclosures: ['auth-session-and-proxy'] },
    public_access_rate_limit_per_minute: { labelKey: 'settings.public_access.rate_limit', inputId: 'public-rate', disclosures: ['public-access-windows'] },
    public_access_external_base_url: { labelKey: 'settings.public_access.share_base_url', inputId: 'public-share-base-url', disclosures: ['public-access-windows'] },
    notifications_instance_url: { labelKey: 'settings.notifications.instance_url', inputId: 'notification-instance-url', disclosures: [NOTIFICATIONS_MORE] },
    notifications_camera_offline_enabled: { labelKey: 'settings.notifications.camera_offline.title', inputId: 'camera-offline-enabled' },
    notifications_camera_offline_grace_seconds: { labelKey: 'settings.notifications.camera_offline.grace_label', inputId: 'camera-offline-grace-seconds' },
    notifications_camera_offline_notify_recovery: { labelKey: 'settings.notifications.camera_offline.recovery_label', inputId: 'camera-offline-notify-recovery' },
    inference_provider: { labelKey: 'settings.detection.inference_provider', inputId: 'inference-provider', disclosures: [IDENTIFICATION_MORE] },
    secondary_model_id: { labelKey: 'settings.models.second_opinion_title', inputId: 'secondary-model-id' },
    secondary_model_idle_unload_seconds: { labelKey: 'settings.models.second_opinion_unload_title', inputId: 'secondary-model-idle-unload' },
    image_execution_mode: { labelKey: 'settings.detection.execution_mode', inputId: 'image-execution-mode', disclosures: [IDENTIFICATION_MORE, 'detection-memory-advanced'] },
    live_worker_count: { labelKey: 'settings.detection.worker_counts_live', inputId: 'live-worker-count', disclosures: [IDENTIFICATION_MORE, 'detection-memory-advanced'] },
    background_worker_count: { labelKey: 'settings.detection.worker_counts_background', inputId: 'background-worker-count', disclosures: [IDENTIFICATION_MORE, 'detection-memory-advanced'] }
};

/** Every field with a place of its own, so a test can hold each place to the markup. */
export function settingsFieldPlaces(): Array<[string, SettingsFieldPlace]> {
    return Object.entries(FIELD_PLACES);
}

/** Where a field is shown, or null for one without its own input (its part is then the pointer). */
export function settingsFieldPlace(field: string): SettingsFieldPlace | null {
    return FIELD_PLACES[field] ?? null;
}

/**
 * The refused field to show first: one in the section already open, so a correction there needs no
 * jump, otherwise the first in navigation order.
 */
export function firstRefusedField(fields: readonly string[], openSection: SettingsSection): string | null {
    const located = fields.map((field, order) => ({ field, order, section: settingsFieldSection(field) }));
    const here = located.find((entry) => entry.section === openSection);
    if (here) return here.field;
    const rank = (section: SettingsSection | null) => (section === null ? SETTINGS_SECTION_ORDER.length : SETTINGS_SECTION_ORDER.indexOf(section));
    const sorted = [...located].sort((a, b) => rank(a.section) - rank(b.section) || a.order - b.order);
    return sorted[0]?.field ?? null;
}
