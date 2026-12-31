import { API_BASE, apiFetch, handleResponse } from './core';
import { extractApiErrorMessage } from './error-message';
import { settingsFieldErrors, type SettingsFieldError } from '../settings/field-errors';
import type { paths, components } from './generated/openapi';
import type { BirdModelRegionOverride } from '../settings/bird-model-region-override';
import type { CropModelOverride, CropSourceOverride } from '../settings/crop-overrides';

/** The saved blocked entries that visible captures are still named as. */
export type BlockedSpeciesLeftovers = components['schemas']['BlockedSpeciesLeftoversResponse'];

/** Read-only: captures that kept a name blocked after they were saved. Owner only. */
export async function fetchBlockedSpeciesLeftovers(): Promise<BlockedSpeciesLeftovers> {
    const response = await apiFetch(`${API_BASE}/settings/blocked-species/leftovers`);
    return handleResponse<BlockedSpeciesLeftovers>(response);
}

type SpeciesEntryNames = components['schemas']['SpeciesEntryNamesResponse'];

/**
 * The name each saved species entry is shown under, in the request language, in the order given.
 * Null where an entry has no identity to name it by. Owner only; saves nothing.
 */
export async function fetchSpeciesEntryNames(entries: BlockedSpeciesEntry[]): Promise<(string | null)[]> {
    const response = await apiFetch(`${API_BASE}/settings/species-names`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entries })
    });
    return (await handleResponse<SpeciesEntryNames>(response)).names;
}

export interface BlockedSpeciesEntry {
    scientific_name?: string | null;
    common_name?: string | null;
    taxa_id?: number | null;
}

export type NotificationSpeciesFilterMode = 'none' | 'blacklist' | 'whitelist';

export type ClassificationImageSource = NonNullable<components['schemas']['SettingsResponse']['classification_image_source']>;

export interface Settings {
    frigate_url: string;
    frigate_ingest_labels?: string[];
    frigate_external_url: string;
    mqtt_server: string;
    mqtt_port: number;
    mqtt_auth: boolean;
    mqtt_username?: string;
    mqtt_password?: string;
    birdnet_enabled: boolean;
    birdnet_url: string;
    birdnet_external_url: string;
    audio_topic: string;
    refill_topic?: string;
    camera_audio_mapping: Record<string, string>;
    camera_roles: Record<string, 'feeder' | 'nest'>;
    garden_cameras: NonNullable<components['schemas']['SettingsResponse']['garden_cameras']>;
    garden_motion_cameras?: NonNullable<components['schemas']['SettingsResponse']['garden_motion_cameras']>;
    garden_motion_confidence?: NonNullable<components['schemas']['SettingsResponse']['garden_motion_confidence']>;
    garden_notifications_enabled?: NonNullable<components['schemas']['SettingsResponse']['garden_notifications_enabled']>;
    garden_notifications_use_bird_channels?: NonNullable<components['schemas']['SettingsResponse']['garden_notifications_use_bird_channels']>;
    garden_notification_channels?: NonNullable<components['schemas']['SettingsResponse']['garden_notification_channels']>;
    garden_notifications_include_photo?: NonNullable<components['schemas']['SettingsResponse']['garden_notifications_include_photo']>;
    garden_automatic_naming?: NonNullable<components['schemas']['SettingsResponse']['garden_automatic_naming']>;
    garden_naming_threshold?: NonNullable<components['schemas']['SettingsResponse']['garden_naming_threshold']>;
    garden_domestic_birds?: NonNullable<components['schemas']['SettingsResponse']['garden_domestic_birds']>;
    garden_labels: NonNullable<components['schemas']['SettingsResponse']['garden_labels']>;
    nest_dedupe_minutes: number;
    classification_image_source?: ClassificationImageSource;
    recording_frame_delay_seconds?: NonNullable<components['schemas']['SettingsResponse']['recording_frame_delay_seconds']>;
    clips_enabled: boolean;
    recording_clip_enabled: boolean;
    recording_clip_before_seconds: number;
    recording_clip_after_seconds: number;
    classification_threshold: number;
    classification_min_confidence: number;
    live_worker_count?: number | null;
    background_worker_count?: number | null;
    cameras: string[];
    retention_days: number;
    maintenance_max_concurrent?: number;
    frigate_missing_behavior?: 'mark_missing' | 'keep' | 'delete' | string;
    auto_purge_missing_clips: boolean;
    auto_purge_missing_snapshots: boolean;
    auto_analyze_unknowns: boolean;
    /** HH:MM in `instance_timezone`. */
    auto_analyze_unknowns_time?: string;
    /** Read-only: environment variables that will replace a saved setting at the next restart. */
    undone_at_restart?: string[];
    /** Read-only: the server's time zone (TZ). */
    instance_timezone?: string;
    blocked_labels: string[];
    blocked_species: BlockedSpeciesEntry[];
    /** Species whose new captures wait in Needs your call (#1389). */
    held_species?: BlockedSpeciesEntry[];
    notify_on_held_species?: boolean;
    trust_frigate_sublabel: boolean;
    write_frigate_sublabel: boolean;
    display_common_names: boolean;
    scientific_name_primary: boolean;
    personalized_rerank_enabled: boolean;
    range_filter_enabled?: boolean;
    range_filter_region_level?: NonNullable<components['schemas']['SettingsResponse']['range_filter_region_level']>;
    auto_video_classification: boolean;
    video_classification_delay: number;
    video_classification_max_retries: number;
    video_classification_frames: number;
    bird_crop_detector_tier?: 'fast' | 'accurate' | string;
    bird_crop_accurate_detector?: 'yolox_tiny' | 'rfdetr_nano' | string;
    bird_crop_inference_provider?: NonNullable<components['schemas']['SettingsResponse']['bird_crop_inference_provider']>;
    bird_crop_source_priority?: 'frigate_hints_first' | 'crop_model_first' | 'crop_model_only' | 'frigate_hints_only' | string;
    bird_model_region_override?: BirdModelRegionOverride;
    secondary_model_id?: string | null;
    secondary_model_idle_unload_seconds?: number;
    active_model_id?: string | null;
    crop_model_overrides?: Record<string, CropModelOverride>;
    crop_source_overrides?: Record<string, CropSourceOverride>;
    image_execution_mode?: 'in_process' | 'subprocess' | string;
    strict_non_finite_output?: boolean;
    inference_provider: 'auto' | 'cpu' | 'cuda' | 'intel_gpu' | 'intel_cpu' | string;
    ai_pricing_json: string;
    video_classification_circuit_open?: boolean;
    video_classification_circuit_until?: string | null;
    video_classification_circuit_failures?: number;
    audio_buffer_hours?: number;
    audio_correlation_window_seconds?: number;
    media_cache_clips: boolean;
    media_cache_high_quality_event_snapshots: boolean;
    media_cache_high_quality_event_snapshot_bird_crop: boolean;
    media_cache_high_quality_event_snapshot_jpeg_quality: number;
    media_cache_retention_days: number;
    media_cache_per_species_maximum: NonNullable<components['schemas']['SettingsResponse']['media_cache_per_species_maximum']>;
    media_cache_max_size_mb: NonNullable<components['schemas']['SettingsResponse']['media_cache_max_size_mb']>;
    media_cache_automatic_multi_bird_scan?: NonNullable<components['schemas']['SettingsResponse']['media_cache_automatic_multi_bird_scan']>;
    media_cache_bird_scan_mode: NonNullable<components['schemas']['SettingsResponse']['media_cache_bird_scan_mode']>;
    media_cache_per_species_minimum: number;
    location_latitude?: number | null;
    location_longitude?: number | null;
    location_state?: string | null;
    location_country?: string | null;
    location_automatic?: boolean;
    location_weather_unit_system?: 'metric' | 'imperial' | 'british' | string;
    location_temperature_unit?: 'celsius' | 'fahrenheit' | string;
    birdweather_enabled: boolean;
    birdweather_station_token?: string | null;
    ha_weather_enabled?: boolean;
    ha_weather_base_url?: string | null;
    ha_weather_access_token?: string | null;
    ha_weather_entity?: string | null;
    ha_weather_temperature_entity?: string | null;
    ha_weather_wind_speed_entity?: string | null;
    ha_weather_wind_direction_entity?: string | null;
    ha_weather_cloud_cover_entity?: string | null;
    ha_weather_precipitation_entity?: string | null;
    ha_weather_rain_entity?: string | null;
    ha_weather_snowfall_entity?: string | null;
    ha_weather_illuminance_entity?: string | null;
    ebird_enabled?: boolean;
    ebird_api_key?: string | null;
    ebird_default_radius_km?: number;
    ebird_default_days_back?: number;
    ebird_max_results?: number;
    ebird_locale?: string;
    inaturalist_enabled?: boolean;
    inaturalist_client_id?: string | null;
    inaturalist_client_secret?: string | null;
    inaturalist_default_latitude?: number | null;
    inaturalist_default_longitude?: number | null;
    inaturalist_default_place_guess?: string | null;
    inaturalist_connected_user?: string | null;
    enrichment_mode?: string;
    enrichment_single_provider?: string;
    enrichment_summary_source?: string;
    enrichment_taxonomy_source?: string;
    enrichment_sightings_source?: string;
    enrichment_seasonality_source?: string;
    enrichment_rarity_source?: string;
    enrichment_links_sources?: string[];
    llm_enabled: boolean;
    llm_ready?: boolean;
    llm_provider?: string;
    llm_api_key?: string;
    llm_model?: string;
    llm_analysis_prompt_template?: string;
    llm_conversation_prompt_template?: string;
    llm_chart_prompt_template?: string;
    telemetry_enabled: boolean;
    update_check_enabled?: boolean;
    telemetry_health_enabled?: boolean;
    telemetry_installation_id?: string;
    telemetry_platform?: string;
    telemetry_payload_preview?: Record<string, unknown>;
    notifications_discord_enabled: boolean;
    notifications_discord_webhook_url?: string | null;
    notifications_discord_username: string;
    notifications_pushover_enabled: boolean;
    notifications_pushover_user_key?: string | null;
    notifications_pushover_api_token?: string | null;
    notifications_pushover_priority: number;
    notifications_pushover_device?: string | null;
    notifications_telegram_enabled: boolean;
    notifications_telegram_bot_token?: string | null;
    notifications_telegram_chat_id?: string | null;
    notifications_email_enabled: boolean;
    notifications_email_only_on_end: boolean;
    notifications_email_use_oauth: boolean;
    notifications_email_oauth_provider?: string | null;
    notifications_email_connected_email?: string | null;
    notifications_email_gmail_client_id?: string | null;
    notifications_email_gmail_client_secret?: string | null;
    notifications_email_outlook_client_id?: string | null;
    notifications_email_outlook_client_secret?: string | null;
    notifications_email_smtp_host?: string | null;
    notifications_email_smtp_port: number;
    notifications_email_smtp_username?: string | null;
    notifications_email_smtp_password?: string | null;
    notifications_email_smtp_use_tls: boolean;
    notifications_email_from_email?: string | null;
    notifications_email_to_email?: string | null;
    notifications_discord_include_snapshot?: boolean;
    notifications_pushover_include_snapshot?: boolean;
    notifications_telegram_include_snapshot?: boolean;
    notifications_email_include_snapshot: boolean;
    notifications_email_dashboard_url?: string | null;
    notifications_instance_url?: string | null;
    notifications_link_target?: 'yawamf' | 'frigate';
    notifications_filter_species_mode?: NotificationSpeciesFilterMode;
    notifications_filter_species_whitelist: string[];
    notifications_filter_species_whitelist_structured: BlockedSpeciesEntry[];
    notifications_filter_species_blacklist_structured: BlockedSpeciesEntry[];
    notifications_filter_min_confidence: number;
    notifications_filter_audio_confirmed_only: boolean;
    notification_language: string;
    notifications_mode: string;
    notifications_notify_on_insert: boolean;
    notifications_notify_on_update: boolean;
    notifications_delay_until_video: boolean;
    notifications_video_fallback_timeout: number;
    notifications_notification_cooldown_minutes: number;
    notifications_camera_offline_enabled?: boolean;
    notifications_camera_offline_grace_seconds?: number;
    notifications_camera_offline_notify_recovery?: boolean;
    notifications?: {
        discord?: { enabled: boolean };
        pushover?: { enabled: boolean };
        telegram?: { enabled: boolean };
        email?: { enabled: boolean };
    };
    accessibility_high_contrast: boolean;
    accessibility_dyslexia_font: boolean;
    accessibility_reduced_motion: boolean;
    accessibility_live_announcements: boolean;
    appearance_explorer_view?: 'cards' | 'list';
    /** Captures of one species on one camera this many seconds apart or closer are one visit. */
    visit_gap_seconds?: number;
    appearance_font_theme?: string;
    appearance_color_theme?: string;
    auth_enabled: boolean;
    auth_username: string;
    auth_has_password: boolean;
    auth_session_expiry_hours: number;
    auth_password?: string;
    auth_recovery_email?: string | null;
    auth_sso_google_enabled?: boolean;
    auth_sso_google_client_id?: string | null;
    auth_sso_google_client_secret?: string | null;
    auth_sso_google_allowed_identities?: string[];
    auth_sso_github_enabled?: boolean;
    auth_sso_github_client_id?: string | null;
    auth_sso_github_client_secret?: string | null;
    auth_sso_github_allowed_identities?: string[];
    auth_sso_oidc_enabled?: boolean;
    auth_sso_oidc_display_name?: string | null;
    auth_sso_oidc_issuer_url?: string | null;
    auth_sso_oidc_client_id?: string | null;
    auth_sso_oidc_client_secret?: string | null;
    auth_sso_oidc_scopes?: string | null;
    auth_sso_oidc_group_claim?: string | null;
    auth_sso_oidc_allowed_identities?: string[];
    trusted_proxy_hosts?: string[];
    debug_ui_enabled?: boolean;
    beta_garden_animals?: boolean;
    public_access_enabled: boolean;
    public_access_show_camera_names: boolean;
    public_access_show_ai_conversation?: boolean;
    public_access_allow_clip_downloads?: boolean;
    public_access_show_audio?: boolean;
    public_access_show_snapshots?: boolean;
    public_access_show_clips?: boolean;
    public_access_location_precision?: 'approximate' | 'exact' | string;
    public_access_historical_days_mode?: string;
    public_access_historical_days: number;
    public_access_media_days_mode?: string;
    public_access_media_historical_days: number;
    public_access_rate_limit_per_minute: number;
    public_access_external_base_url?: string | null;
    species_info_source?: string;
    date_format?: string;
    time_format?: string;
}

export type SettingsUpdate = paths['/api/settings']['post']['requestBody'];

export async function fetchSettings(): Promise<Settings> {
    const response = await apiFetch(`${API_BASE}/settings`);
    return handleResponse<Settings>(response);
}

type SettingsUpdateListener = (settings: SettingsUpdate) => void;
const settingsUpdateListeners = new Set<SettingsUpdateListener>();

/** Confirmed writes from another local view, such as the setup wizard. */
export function subscribeSettingsUpdates(listener: SettingsUpdateListener): () => void {
    settingsUpdateListeners.add(listener);
    return () => { settingsUpdateListeners.delete(listener); };
}

type SettingsChangeListener = (changedFields: readonly string[] | null) => void;
const settingsChangeListeners = new Set<SettingsChangeListener>();

/**
 * Settings saved anywhere: this tab, another one, or Block this species and its Undo. The server
 * says which fields changed; `null` when it did not.
 */
export function subscribeSettingsChanged(listener: SettingsChangeListener): () => void {
    settingsChangeListeners.add(listener);
    return () => { settingsChangeListeners.delete(listener); };
}

/** Passes on the server's `settings_updated` notice to every view that holds a copy of the settings. */
export function announceSettingsChanged(changedFields: readonly string[] | null): void {
    for (const listener of settingsChangeListeners) {
        try { listener(changedFields); }
        catch { console.error('Failed to follow a settings change'); }
    }
}

/** A save the server refused because of the values sent; nothing was written. */
export class SettingsSaveRejected extends Error {
    readonly status = 422;
    readonly fieldErrors: SettingsFieldError[];

    constructor(message: string, fieldErrors: SettingsFieldError[]) {
        super(message);
        this.name = 'SettingsSaveRejected';
        this.fieldErrors = fieldErrors;
    }
}

export async function updateSettings(settings: SettingsUpdate): Promise<{ status: string }> {
    const response = await apiFetch(`${API_BASE}/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(settings),
    });
    if (response.status === 422) {
        const payload: unknown = await response.json().catch(() => null);
        const detail = payload && typeof payload === 'object' ? (payload as { detail?: unknown }).detail : undefined;
        throw new SettingsSaveRejected(extractApiErrorMessage(payload, 'HTTP 422'), settingsFieldErrors(detail));
    }
    const result = await handleResponse<{ status: string }>(response);
    for (const listener of settingsUpdateListeners) {
        try { listener(settings); }
        catch { console.error('Failed to reconcile saved settings'); }
    }
    return result;
}

export type ConfigBackupImportResult = components['schemas']['SettingsImportResponse'];

export async function exportConfigBackup(options?: { includeSecrets?: boolean }): Promise<{ blob: Blob; filename: string }> {
    const includeSecrets = options?.includeSecrets ?? true;
    const url = includeSecrets
        ? `${API_BASE}/settings/export`
        : `${API_BASE}/settings/export?include_secrets=false`;
    const response = await apiFetch(url);
    if (!response.ok) {
        await handleResponse<never>(response);
    }
    const disposition = response.headers.get('Content-Disposition') || '';
    const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
    const fallbackFilename = includeSecrets ? 'yawamf-config-backup.json' : 'yawamf-config-backup-redacted.json';
    const filename = filenameMatch?.[1] || fallbackFilename;
    return {
        blob: await response.blob(),
        filename,
    };
}

export async function importConfigBackup(payload: unknown): Promise<ConfigBackupImportResult> {
    const response = await apiFetch(`${API_BASE}/settings/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    });
    return handleResponse<ConfigBackupImportResult>(response);
}

/** The display preferences a viewer needs, served to guest and owner alike. */
export type PublicSettings = components['schemas']['PublicSettings'];

export async function fetchPublicSettings(): Promise<PublicSettings> {
    const response = await apiFetch(`${API_BASE}/settings/public`);
    return handleResponse<PublicSettings>(response);
}
