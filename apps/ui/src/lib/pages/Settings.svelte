<script lang="ts">
    import { onMount, onDestroy, tick, untrack } from 'svelte';
    import { hasImportNotes, keptImportNotes } from '../settings/kept-import-notes';
    import type { NotificationLinkTarget } from '../settings/notification-link';
    import { canonicalSettingsPath, settingsPartFromAnchor, settingsPartPath, settingsSectionFromRoute, settingsSectionOfPart, settingsSectionPath, SETTINGS_SECTION_PARTS, type SettingsPart, type SettingsSection } from '../settings/settings-route';
    import {
        fetchSettings,
        updateSettings,
        subscribeSettingsUpdates,
        subscribeSettingsChanged,
        fetchFrigateConfig,
        fetchClassifierStatus,
        downloadDefaultModel,
        fetchMaintenanceStats,
        runCleanup,
        clearAllFavorites,
        purgeMissingMedia,
        runBackfill,
        runWeatherBackfill,
        startBackfillJob,
        startWeatherBackfillJob,
        getBackfillStatus,
        fetchCacheStats,
        runCacheCleanup,
        fetchTaxonomyStatus,
        startTaxonomySync,
        fetchTimezoneRepairPreview,
        applyTimezoneRepair,
        resetDatabase,
        fetchResetPreview,
        clearClassificationFeedback,
        type FeedbackClearSource,
        fetchAudioSources,
        searchSpecies,
        fetchRecordingClipCapability,
        readVersion,
        initiateGmailOAuth,
        initiateOutlookOAuth,
        disconnectEmailOAuth,
        initiateInaturalistOAuth,
        disconnectInaturalistOAuth,
        sendTestEmail,
        exportEbirdCsv,
        exportConfigBackup,
        importConfigBackup,
        type ClassifierStatus,
        type MaintenanceStats,
        type BackfillResult,
        type WeatherBackfillResult,
        type BackfillJobStatus,
        type CacheStats,
        type CacheCleanupResult,
        type TaxonomySyncStatus,
        type TimezoneRepairPreview,
        type VersionInfo,
        type AnalysisStatus,
        type AudioSourceOption,
        type PurgeMissingMediaResult,
        type RecordingClipCapability
    } from '../api';
    import { SettingsSaveRejected, type BlockedSpeciesEntry, type ClassificationImageSource, type ConfigBackupImportResult, type NotificationSpeciesFilterMode, type Settings as SettingsPayload, type SettingsUpdate } from '../api/settings';
    import { ApiRequestError, onRequestsIdle } from '../api/core';
    import { themeStore, type Theme } from '../stores/theme.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { analysisQueueStatusStore } from '../stores/analysis_queue_status.svelte';
    import { unknownAnalysisStore } from '../stores/unknown_analysis.svelte';
    import { pageRefreshAction } from '../stores/page_refresh_action.svelte';
    import { toAppPath } from '../app/url-base';
    import { applyRouteNavigation } from '../utils/modal-history';
    import { authStore } from '../stores/auth.svelte';
    import { systemStatusStore } from '../stores/system_status.svelte';
    import { mapGuarded, type Guarded } from '../api/core';
    import { followRevisions } from '../app/revision-follower';
    import { passwordProblemMessage, validateAuthSettingsSave } from '../auth-password-policy';
    import { toastStore } from '../stores/toast.svelte';
    import { confirmAction, type ConfirmWording } from '../stores/confirm_dialog.svelte';
    import { measuredCount } from '../settings/measured-count';
    import { resetWithConfirmedCount } from '../settings/reset-history';
    import { jobProgressStore } from '../stores/job_progress.svelte';
    import { logger } from '../utils/logger';
    import { notificationCenter } from '../stores/notification_center.svelte';
    import type { GardenNotificationChannel } from '../api/garden';
    import { notificationPolicy } from '../notifications/policy';
    import {
        formatBackfillProgressSummary,
        resolveRunningBackfillMessage,
        updateScopedBackfillProgress
    } from '../backfill/progress';
    import { formatTerminalBackfillMessage, isBackfillTerminalTransition } from '../backfill/terminal-message';
    import { _, json, locale } from 'svelte-i18n';
    import { setAppLocale } from '../i18n';
    import UndoneAtRestart from '../components/settings/UndoneAtRestart.svelte';
    import SettingsTabs from '../components/settings/SettingsTabs.svelte';
    import type { SettingsSearchLanding } from '../components/settings/SettingsSearch.svelte';
    import { settingsSearchEntry, settingsSearchSection, type SettingsSearchEntry } from '../settings/settings-search-index';
    import { messageWords } from '../settings/settings-search';
    import { settingsScrollBehaviour } from '../settings/scroll-behaviour';
    import CamerasSection from '../components/settings/sections/CamerasSection.svelte';
    import IdentificationSection from '../components/settings/sections/IdentificationSection.svelte';
    import NotificationsSection from '../components/settings/sections/NotificationsSection.svelte';
    import IntegrationsSection from '../components/settings/sections/IntegrationsSection.svelte';
    import AccessSection from '../components/settings/sections/AccessSection.svelte';
    import StorageSection from '../components/settings/sections/StorageSection.svelte';
    import DisplaySection from '../components/settings/sections/DisplaySection.svelte';
    import SectionAside from '../components/settings/sections/SectionAside.svelte';
    import { sessionTests, type TestedSubsystem } from '../settings/session-tests.svelte';
    import { draftSignature } from '../settings/draft-signature';
    import { NOTIFICATION_CHANNELS_SECTION_ID } from '../settings/notification-policy';
    import { settingsMoreId, settingsPartIsInMore } from '../settings/settings-more';
    import {
        loadConnectionSettings,
        loadGardenNotificationSettings,
        SETTINGS_PART_LOADERS
    } from '../components/settings/sections/part-loaders';
    import SettingsPage from '../components/settings/_primitives/SettingsPage.svelte';
    import type { DomesticBirdKey } from '../utils/domestic-birds';
    import { locationChangedFields } from '../settings/location-dirty';
    import { retentionShrinks } from '../settings/retention-change';
    import {
        inferenceProviderForSave,
        parseInferenceProvider,
        reconcileSavedInferenceProvider,
        type InferenceProvider
    } from '../settings/inference-providers';
    import { reconcileSavedSecondaryModel } from '../utils/second-opinion';
    import { getErrorMessage } from '../utils/error-handling';
    import { createSupersedingRead } from '../utils/latest-request';
    import { holdInPlace, listenForReaderIntent, watchElementSizes, whenSectionReady } from '../utils/part-landing';

    // Every tab is its own chunk, loaded when it is opened (see the loaders above).
    import { appearanceSection, type AppearanceDraft } from '../settings/appearance-section';
    import { accessibilitySection, type AccessibilityDraft } from '../settings/accessibility-section';
    import { accessibilityPreview } from '../stores/accessibility_preview.svelte';
    import { enrichmentSection, type EnrichmentDraft } from '../settings/enrichment-section';
    import { aiSection, editAiDraft, type AiDraft } from '../settings/ai-section';
    import { sectionChangedFields } from '../settings/section-adapter';
    import { changedFields, firstRefusedField, settingsFieldPart, settingsFieldPlace, settingsFieldSection, summarizeUnsaved } from '../settings/settings-fields';
    import { rangeFieldError, standingFieldErrors, type SettingsFieldError } from '../settings/field-errors';
    import { provideSettingsFieldErrors } from '../settings/field-error-context';
    import { unsavedChanges } from '../stores/unsaved-changes';
    import { SettingsDisclosures, provideSettingsDisclosures } from '../settings/disclosures.svelte';
    import { RUNTIME_PROBLEM_OPENS, runtimeProblemKey } from '../settings/runtime-problem';
    import { currentAccessIdentity, draftFromForm, mergeDraft, SECRET_FIELDS, unsavedDraft, type DraftConflict } from '../settings/unsaved-draft';
    import { conflictValueText } from '../settings/conflict-values';
    import {
        buildBirdModelRegionOverrideSettings,
        resolveBirdModelRegionOverrideFromSettings,
    } from '../settings/bird-model-region-override';
    import { parseBirdFinder, type BirdFinder, type BirdFinderProvider } from '../settings/bird-finder';
    import {
        mergeBlockedSpeciesEntries,
        migrateLegacyBlockedLabels,
    } from '../settings/blocked-species';
    import { blockedListsEdited, blockedListsMayHaveChanged, blockedListsRead, withBlockedListsSave, type BlockedLists, type BlockedListsRead } from '../settings/blocked-lists-sync';
    import { changedSince, editedFields, filledAfterAdopting, replayListEdits, withCompanions } from '../settings/form-edits';
    import { getRecommendedLlmModel } from '../settings/llm-models';
    import { savedNotifyMode, savedTrustedProxyHosts, type NotifyMode } from '../settings/notification-mode';

    let {
        onNavigate,
        currentRoute,
        currentHash
    }: {
        onNavigate?: (path: string, opts?: { replace?: boolean }) => void;
        currentRoute?: string;
        /** The address's fragment (`#models`), which names a part. Without it, a fragment in the route is used. */
        currentHash?: string;
    } = $props();

    function normalizeFrigateMissingBehavior(value: unknown): 'mark_missing' | 'keep' | 'delete' {
        return value === 'keep' || value === 'delete' ? value : 'mark_missing';
    }

    function normalizePublicDaysMode(value: unknown): 'retention' | 'custom' {
        return value === 'custom' ? 'custom' : 'retention';
    }

    let frigateUrl = $state('');
    let frigateIngestLabels = $state('bird');
    let frigateExternalUrl = $state('');
    let mqttServer = $state('');
    let mqttPort = $state(1883);
    let mqttAuth = $state(false);
    let mqttUsername = $state('');
    let mqttPassword = $state('');
    let mqttPasswordSaved = $state(false);
    let audioTopic = $state('birdnet/text');
    let refillTopic = $state('');
    let cameraAudioMapping = $state<Record<string, string>>({});
    let cameraRoles = $state<Record<string, 'feeder' | 'nest'>>({});
    let gardenCameras = $state<string[]>([]);
    let gardenLabels = $state('cat, dog');
    let gardenMotionCameras = $state<string[]>([]);
    let gardenMotionConfidence = $state(0.5);
    let gardenNotificationsEnabled = $state(false);
    let gardenNotificationChannels = $state<GardenNotificationChannel[]>([]);
    let gardenNotificationsUseBirdChannels = $state(true);
    let gardenNotificationsIncludePhoto = $state(true);
    let gardenAutomaticNaming = $state(true);
    let gardenNamingThreshold = $state(0.8);
    let gardenDomesticBirds = $state<DomesticBirdKey[]>([]);
    let nestDedupeMinutes = $state(30);
    let birdnetSourceOptions = $state<AudioSourceOption[]>([]);
    let loadingBirdnetSources = $state(false);
    let birdnetSourcesError = $state<string | null>(null);
    let audioBufferHours = $state(24);
    let audioCorrelationWindowSeconds = $state(300);
    let classificationImageSource = $state<ClassificationImageSource>('frigate_snapshot');
    let recordingFrameDelaySeconds = $state(12);
    let clipsEnabled = $state(true);
    let recordingClipEnabled = $state(false);
    let recordingClipBeforeSeconds = $state(30);
    let recordingClipAfterSeconds = $state(90);
    let recordingClipCapability = $state<RecordingClipCapability | null>(null);
    let recordingClipCapabilityLoading = $state(false);
    let threshold = $state(0.7);
    let minConfidence = $state(0.4);
    let liveWorkerCount = $state<number | null>(null);
    let backgroundWorkerCount = $state<number | null>(null);
    let trustFrigateSublabel = $state(true);
    let writeFrigateSublabel = $state(true);
    // The font and colour live in the theme store so a choice previews across the app before
    // Apply; the rest of the Appearance draft is held here.
    let appearanceChoices = $state<Omit<AppearanceDraft, 'fontTheme' | 'colorTheme'>>({
        displayCommonNames: true,
        scientificNamePrimary: false,
        explorerView: 'cards',
        dateFormat: 'locale',
        timeFormat: 'locale'
    });
    const appearanceDraft: AppearanceDraft = $derived({
        ...appearanceChoices,
        fontTheme: themeStore.fontTheme,
        colorTheme: themeStore.colorTheme
    });
    let personalizedRerankEnabled = $state(false);
    let visitGapSeconds = $state(60);
    let rangeFilterEnabled = $state(false);
    let rangeFilterRegionLevel = $state<'county' | 'state' | 'country'>('county');
    let autoVideoClassification = $state(false);
    let videoClassificationDelay = $state(30);
    let videoClassificationMaxRetries = $state(3);
    let videoClassificationFrames = $state(15);
    let birdModelRegionOverride = $state<'auto' | 'eu' | 'na'>('auto');
    let secondaryModelId = $state<string | null>(null);
    let secondaryModelIdleUnloadSeconds = $state(90);
    let birdFinder = $state<BirdFinder>('yolox_tiny');
    let birdFinderProvider = $state<BirdFinderProvider>('auto');
    let imageExecutionMode = $state<'in_process' | 'subprocess' | string>('subprocess');
    let inferenceProvider = $state<InferenceProvider>('auto');
    let videoCircuitOpen = $state(false);
    let videoCircuitUntil = $state<string | null>(null);
    let videoCircuitFailures = $state(0);
    let selectedCameras = $state<string[]>([]);
    let retentionDays = $state(0);
    let maintenanceMaxConcurrent = $state(1);
    let frigateMissingBehavior = $state<'mark_missing' | 'keep' | 'delete'>('mark_missing');
    let autoPurgeMissingClips = $state(false);
    let autoPurgeMissingSnapshots = $state(false);
    // The server's default (config_models.py), for a server too old to send the setting.
    const DEFAULT_ANALYSIS_TIME = '02:00';
    let autoAnalyzeUnknowns = $state(false);
    let autoAnalyzeUnknownsTime = $state(DEFAULT_ANALYSIS_TIME);
    let blockedLabels = $state<string[]>([]);
    let blockedSpecies = $state<BlockedSpeciesEntry[]>([]);
    let heldSpecies = $state<BlockedSpeciesEntry[]>([]);
    let notifyOnHeldSpecies = $state(false);
    let blockedLabelsBaseline = $state<string[]>([]);
    let blockedSpeciesBaseline = $state<BlockedSpeciesEntry[]>([]);
    let heldSpeciesBaseline = $state<BlockedSpeciesEntry[]>([]);
    // The lists as the server last gave them and as the form shows them. A save sends only the
    // owner's own edits against them, so a block or an undo made elsewhere meanwhile is kept.
    let blockedListsLastRead: BlockedListsRead = blockedListsRead({ labels: [], species: [], held: [] }, { legacyBlockedLabels: [], shownAs: [] });

    // Taxonomy Sync State
    let taxonomyStatus = $state<TaxonomySyncStatus | null>(null);
    let syncingTaxonomy = $state(false);
    let taxonomyPollInterval: ReturnType<typeof setInterval> | undefined;
    // The repair starts as a background task after the request returns, so the first
    // status reads can still say idle. Keep polling for a bounded while after starting:
    // a run with nothing to repair finishes before it is ever seen running.
    const TAXONOMY_START_GRACE_MS = 15_000;
    let settingsLoadFailed = $state(false);
    /** A read the shell finished this recently is the same answer a second request would get. */
    const SHARED_SETTINGS_READ_MS = 5_000;
    let taxonomyAwaitingStartUntil = 0;
    let taxonomyStatusLoading = false;

    // Location Settings
    let locationLat = $state<number | null>(null);
    let locationLon = $state<number | null>(null);
    let locationState = $state('');
    let locationCountry = $state('');
    let locationAuto = $state(true);
    let locationWeatherUnitSystem = $state<'metric' | 'imperial' | 'british'>('metric');

    // BirdNET-Go Settings
    let birdnetEnabled = $state(true);
    let birdnetUrl = $state('');
    let birdnetExternalUrl = $state('');

    // BirdWeather Settings
    let birdweatherEnabled = $state(false);
    let birdweatherStationToken = $state('');
    let birdweatherStationTokenSaved = $state(false);
    let haWeatherEnabled = $state(false);
    let haWeatherBaseUrl = $state('');
    let haWeatherAccessToken = $state('');
    let haWeatherAccessTokenSaved = $state(false);
    let haWeatherEntity = $state('');
    let haWeatherTemperatureEntity = $state('');
    let haWeatherWindSpeedEntity = $state('');
    let haWeatherWindDirectionEntity = $state('');
    let haWeatherCloudCoverEntity = $state('');
    let haWeatherPrecipitationEntity = $state('');
    let haWeatherRainEntity = $state('');
    let haWeatherSnowfallEntity = $state('');
    let haWeatherIlluminanceEntity = $state('');

    // iNaturalist Settings
    let inaturalistEnabled = $state(false);
    let inaturalistClientId = $state('');
    let inaturalistClientSecret = $state('');
    let inaturalistClientIdSaved = $state(false);
    let inaturalistClientSecretSaved = $state(false);
    let inaturalistDefaultLat = $state<number | null>(null);
    let inaturalistDefaultLon = $state<number | null>(null);
    let inaturalistDefaultPlace = $state('');
    let inaturalistConnectedUser = $state<string | null>(null);

    let aiDraft = $state<AiDraft>({
        llmEnabled: false,
        llmProvider: 'gemini',
        llmApiKey: '',
        llmApiKeySaved: false,
        llmModel: getRecommendedLlmModel('gemini'),
        llmAnalysisPromptTemplate: '',
        llmConversationPromptTemplate: '',
        llmChartPromptTemplate: '',
        aiPricingJson: '[]'
    });

    // Telemetry
    let telemetryEnabled = $state(true);
    let telemetryHealthEnabled = $state(false);
    let telemetryInstallationId = $state<string | undefined>(undefined);
    let telemetryPlatform = $state<string | undefined>(undefined);
    let telemetryPayloadPreview = $state<Record<string, unknown> | undefined>(undefined);

    // Authentication + Public Access
    let authEnabled = $state(false);
    let authUsername = $state('admin');
    let authHasPassword = $state(false);
    let authPassword = $state('');
    let authPasswordConfirm = $state('');
    let authRecoveryEmail = $state('');
    let authSsoGoogleEnabled = $state(false);
    let authSsoGoogleClientId = $state('');
    let authSsoGoogleClientSecret = $state('');
    let authSsoGoogleClientSecretSaved = $state(false);
    let authSsoGoogleAllowedIdentities = $state('');
    let authSsoGithubEnabled = $state(false);
    let authSsoGithubClientId = $state('');
    let authSsoGithubClientSecret = $state('');
    let authSsoGithubClientSecretSaved = $state(false);
    let authSsoGithubAllowedIdentities = $state('');
    let authSsoOidcEnabled = $state(false);
    let authSsoOidcDisplayName = $state('OpenID Connect');
    let authSsoOidcIssuerUrl = $state('');
    let authSsoOidcClientId = $state('');
    let authSsoOidcClientSecret = $state('');
    let authSsoOidcClientSecretSaved = $state(false);
    let authSsoOidcClearClientSecret = $state(false);
    let authSsoOidcScopes = $state('openid email profile');
    let authSsoOidcGroupClaim = $state('groups');
    let authSsoOidcAllowedIdentities = $state('');
    let authSessionExpiryHours = $state(168);
    let trustedProxyHosts = $state<string[]>([]);
    let trustedProxyHostsSuggested = $state(false);
    let newTrustedProxyHost = $state('');
    let publicAccessEnabled = $state(false);
    let publicAccessShowCameraNames = $state(true);
    let publicAccessShowAiConversation = $state(false);
    let publicAccessAllowClipDownloads = $state(false);
    let publicAccessShowAudio = $state(true);
    let publicAccessShowSnapshots = $state(true);
    let publicAccessShowClips = $state(true);
    let publicAccessLocationPrecision = $state<'approximate' | 'exact'>('approximate');
    let publicAccessHistoricalDaysMode = $state<'retention' | 'custom'>('retention');
    let publicAccessHistoricalDays = $state(7);
    let publicAccessMediaDaysMode = $state<'retention' | 'custom'>('retention');
    let publicAccessMediaHistoricalDays = $state(7);
    let publicAccessRateLimitPerMinute = $state(30);
    let publicAccessExternalBaseUrl = $state('');
    let debugUiEnabled = $state(false);
    let strictNonFiniteOutput = $state(true);
    let betaGardenAnimals = $state(false);

    // Notifications
    let discordEnabled = $state(false);
    let discordWebhook = $state('');
    let discordWebhookSaved = $state(false);
    let discordUsername = $state('YA-WAMF');

    let pushoverEnabled = $state(false);
    let pushoverUser = $state('');
    let pushoverUserSaved = $state(false);
    let pushoverToken = $state('');
    let pushoverTokenSaved = $state(false);
    let pushoverPriority = $state(0);
    let pushoverDevice = $state('');
    let discordIncludeSnapshot = $state(true);
    let pushoverIncludeSnapshot = $state(true);
    let telegramIncludeSnapshot = $state(true);

    let telegramEnabled = $state(false);
    let telegramToken = $state('');
    let telegramTokenSaved = $state(false);
    let telegramChatId = $state('');
    let telegramChatIdSaved = $state(false);

    let emailEnabled = $state(false);
    let emailUseOAuth = $state(false);
    let emailOAuthProvider = $state<string | null>(null);
    let emailConnectedEmail = $state<string | null>(null);
    let emailOnlyOnEnd = $state(false);
    let emailSmtpHost = $state('');
    let emailSmtpPort = $state(587);
    let emailSmtpUsername = $state('');
    let emailSmtpPassword = $state('');
    let emailSmtpPasswordSaved = $state(false);
    let emailSmtpUseTls = $state(true);
    let emailFromEmail = $state('');
    let emailToEmail = $state('');
    let emailIncludeSnapshot = $state(true);
    let emailDashboardUrl = $state('');
    let instanceUrl = $state('');
    let notifyLinkTarget = $state<NotificationLinkTarget>('yawamf');
    let emailGmailClientId = $state('');
    let emailGmailClientSecret = $state('');
    let emailGmailClientSecretSaved = $state(false);
    let emailOutlookClientId = $state('');
    let emailOutlookClientSecret = $state('');
    let emailOutlookClientSecretSaved = $state(false);

    let notificationLanguage = $state('en');

    let filterWhitelist = $state<string[]>([]);
    let filterSpeciesMode = $state<NotificationSpeciesFilterMode>('none');
    let filterSpeciesEntries = $state<BlockedSpeciesEntry[]>([]);
    let filterConfidence = $state(0.7);
    let filterAudioOnly = $state(false);
    let notifyMode = $state<NotifyMode>('standard');
    let notifyOnInsert = $state(true);
    let notifyOnUpdate = $state(false);
    let notifyDelayUntilVideo = $state(false);
    let notifyVideoFallbackTimeout = $state(45);
    let notifyCooldownMinutes = $state(0);
    let cameraOfflineEnabled = $state(false);
    let cameraOfflineGraceSeconds = $state(120);
    let cameraOfflineNotifyRecovery = $state(true);


    function normalizeNotificationSpeciesMode(value: unknown): NotificationSpeciesFilterMode | null {
        return value === 'none' || value === 'blacklist' || value === 'whitelist' ? value : null;
    }

    function inferNotificationSpeciesMode(settings: SettingsPayload): NotificationSpeciesFilterMode {
        const mode = normalizeNotificationSpeciesMode(settings.notifications_filter_species_mode);
        if (mode) return mode;
        const blacklist = settings.notifications_filter_species_blacklist_structured || [];
        const whitelist = settings.notifications_filter_species_whitelist_structured || [];
        const legacyWhitelist = settings.notifications_filter_species_whitelist || [];
        if (blacklist.length > 0) return 'blacklist';
        if (whitelist.length > 0 || legacyWhitelist.length > 0) return 'whitelist';
        return 'none';
    }

    function notificationSpeciesEntriesForMode(settings: SettingsPayload, mode: NotificationSpeciesFilterMode): BlockedSpeciesEntry[] {
        if (mode === 'blacklist') return settings.notifications_filter_species_blacklist_structured || [];
        if (mode === 'whitelist') return settings.notifications_filter_species_whitelist_structured || [];
        return [];
    }

    // Accessibility
    let accessibilityDraft = $state<AccessibilityDraft>({
        highContrast: false,
        dyslexiaFont: false,
        liveAnnouncements: true,
        reducedMotion: false
    });

    // eBird
    let ebirdEnabled = $state(false);
    let ebirdApiKey = $state('');
    let ebirdApiKeySaved = $state(false);
    let ebirdDefaultRadiusKm = $state(25);
    let ebirdDefaultDaysBack = $state(14);
    let ebirdMaxResults = $state(25);
    let ebirdLocale = $state('en');

    // Enrichment sources
    let enrichmentDraft = $state<EnrichmentDraft>({
        enrichmentMode: 'per_enrichment',
        enrichmentSingleProvider: 'wikipedia',
        enrichmentSummarySource: 'wikipedia',
        enrichmentTaxonomySource: 'inaturalist',
        enrichmentSightingsSource: 'disabled',
        enrichmentSeasonalitySource: 'disabled',
        enrichmentRaritySource: 'disabled',
        enrichmentLinksSources: ['wikipedia', 'inaturalist']
    });

    function addTrustedProxyHost() {
        const host = newTrustedProxyHost.trim();
        if (!host) return;
        if (trustedProxyHostsSuggested) {
            trustedProxyHostsSuggested = false;
        }
        if (!trustedProxyHosts.includes(host)) {
            trustedProxyHosts = [...trustedProxyHosts, host];
        }
        newTrustedProxyHost = '';
    }

    function removeTrustedProxyHost(host: string) {
        if (trustedProxyHostsSuggested) {
            trustedProxyHostsSuggested = false;
        }
        trustedProxyHosts = trustedProxyHosts.filter((item) => item !== host);
    }

    function acceptTrustedProxySuggestions() {
        trustedProxyHostsSuggested = false;
    }

    const effectiveTrustedProxyHosts = $derived.by(() => {
        return trustedProxyHostsSuggested ? ['*'] : trustedProxyHosts;
    });













    // Version Info
    const appVersion = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'unknown';
    const appVersionBase = appVersion.includes('+') ? appVersion.split('+')[0] : appVersion;
    let versionInfo = $state<VersionInfo>({
        version: appVersion,
        base_version: appVersionBase,
        git_hash: __GIT_HASH__,
        branch: typeof __APP_BRANCH__ === 'string' ? __APP_BRANCH__ : 'unknown'
    });

    let availableCameras = $state<string[]>([]);
    // Only a successful read says which cameras Frigate has; `availableCameras` falls back to the
    // saved list for the pickers that need names, which must not pass for Frigate's answer.
    let frigateCameras = $state<string[] | null>(null);
    let frigateCamerasFailed = $state(false);
    let camerasLoading = $state(false);

    let loading = $state(true);
    let saving = $state(false);
    // A refused save: the reasons on their fields, and the values they refused, so a corrected
    // field stops being marked as soon as it holds something else.
    let fieldErrors = $state.raw<SettingsFieldError[]>([]);
    let refusedPayload = $state.raw<Record<string, unknown>>({});
    let saveProblem = $state<{ key: string; values?: Record<string, string>; fallback: string } | null>(null);
    let currentTheme: Theme = $state('system');
    let lastFeedbackKey = '';
    let lastFeedbackAt = 0;
    const BACKFILL_TOAST_THROTTLE_MS = 6 * 60 * 60 * 1000;
    const BACKFILL_NOTIFICATION_SYNC_THROTTLE_MS = 1200;

    const normalizeSecret = (value?: string | null) => value === '***REDACTED***' ? '' : (value || '');
    const safeCount = (value: unknown): number => {
        const parsed = Number(value ?? 0);
        return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : 0;
    };
    const toErrorMessage = (error: unknown, fallback: string): string => {
        if (error instanceof Error) {
            return error.message || fallback;
        }
        if (typeof error === 'string' && error.trim().length > 0) {
            return error.trim();
        }
        return fallback;
    };
    const mergeBackfillTotal = (
        previousJobId: string | null,
        previousTotal: number,
        status: BackfillJobStatus | null
    ): { jobId: string | null; total: number } => {
        return updateScopedBackfillProgress(
            { jobId: previousJobId, total: previousTotal },
            status
        );
    };

    function isBackfillNotificationForKind(item: { id: string; meta?: { kind?: unknown } }, kind: 'detections' | 'weather') {
        if (item.id.startsWith(`backfill:${kind}:`)) return true;
        if (!item.id.startsWith('backfill:')) return false;
        return item.meta?.kind === kind;
    }

    function settleBackfillProcessNotifications(kind: 'detections' | 'weather', keepId?: string) {
        const now = Date.now();
        for (const item of notificationCenter.items) {
            if (item.type !== 'process' || item.read) continue;
            if (!isBackfillNotificationForKind(item, kind)) continue;
            if (keepId && item.id === keepId) continue;
            notificationCenter.upsert({
                ...item,
                type: 'update',
                read: true,
                timestamp: now,
                meta: {
                    ...(item.meta ?? {}),
                    source: item.meta?.source ?? 'ui',
                    kind
                }
            });
        }
    }

    function reconcileBackfillNotification(kind: 'detections' | 'weather', status: BackfillJobStatus | null, scopedTotal = 0) {
        if (!status) {
            const prefix = `backfill:${kind}:`;
            jobProgressStore.closeActiveByPrefix(prefix, 'stale');
            return;
        }

        const jobId = status.id || 'unknown';
        const id = `backfill:${kind}:${jobId}`;
        const legacyId = `backfill:${jobId}`;
        if (legacyId !== id) {
            notificationCenter.remove(legacyId);
        }

        const processed = safeCount(status.processed);
        const total = safeCount(status.total);
        const updated = safeCount(status.updated);
        const newDetections = kind === 'weather' ? undefined : safeCount(status.new_detections);
        const skipped = safeCount(status.skipped);
        const errors = safeCount(status.errors);

        const isRunning = status.status === 'running';
        const normalizedTotal = total > 0 ? total : safeCount(scopedTotal);
        const progressTotal = normalizedTotal > 0 ? normalizedTotal : (isRunning ? 0 : processed);
        settleBackfillProcessNotifications(kind, isRunning ? id : undefined);

        let title = kind === 'weather'
            ? $_('notifications.event_weather_backfill')
            : $_('notifications.event_backfill');
        if (status.status === 'completed') {
            title = kind === 'weather'
                ? $_('notifications.event_weather_backfill_done')
                : $_('notifications.event_backfill_done');
        } else if (status.status === 'failed') {
            title = kind === 'weather'
                ? $_('notifications.event_weather_backfill_failed')
                : $_('notifications.event_backfill_failed');
        }

        const signature = [
            status.status,
            processed,
            total,
            updated,
            newDetections,
            skipped,
            errors,
            status.message ?? ''
        ].join('|');
        const syncKey = `settings:backfill-sync:${kind}:${jobId}`;
        const throttleMs = isRunning ? BACKFILL_NOTIFICATION_SYNC_THROTTLE_MS : BACKFILL_TOAST_THROTTLE_MS;
        if (!notificationPolicy.shouldEmit(syncKey, signature, throttleMs)) {
            return;
        }

        let message = formatBackfillProgressSummary(processed, normalizedTotal, updated, skipped, errors, newDetections);
        if (!isRunning) {
            if (status.status === 'failed') {
                message = status.message || $_('notifications.event_backfill_failed');
            } else {
                message = status.message || formatBackfillProgressSummary(processed, normalizedTotal, updated, skipped, errors, newDetections);
            }
        } else {
            message = resolveRunningBackfillMessage(status, message);
        }

        const progressTitle = kind === 'weather'
            ? $_('notifications.event_weather_backfill')
            : $_('notifications.event_backfill');
        if (status.status === 'failed') {
            jobProgressStore.markFailed({
                id,
                kind: kind === 'weather' ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: progressTitle,
                message,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'poll'
            });
        } else if (status.status === 'completed') {
            jobProgressStore.markCompleted({
                id,
                kind: kind === 'weather' ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: progressTitle,
                message,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'poll'
            });
        } else {
            jobProgressStore.upsertRunning({
                id,
                kind: kind === 'weather' ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: progressTitle,
                message,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'poll'
            });
        }

        notificationCenter.upsert({
            id,
            type: isRunning ? 'process' : 'update',
            title,
            message,
            timestamp: Date.now(),
            read: !isRunning,
            meta: {
                source: 'ui',
                route: '/settings',
                kind,
                processed,
                total: normalizedTotal
            }
        });
    }

    function emitTerminalBackfillToast(
        kind: 'detections' | 'weather',
        status: BackfillJobStatus,
        previous: BackfillJobStatus | null,
        type: 'success' | 'error',
        fallbackText: string
    ): boolean {
        // The first poll restores history; only a running job becoming terminal is new feedback.
        if (!isBackfillTerminalTransition(previous, status)) return false;
        const jobId = status.id || 'unknown';
        const terminalState = status.status === 'completed' ? 'completed' : 'failed';
        const key = `settings:backfill-toast:${kind}:${jobId}:${terminalState}`;
        // Terminal toasts should be one-shot per job + terminal state.
        const signature = `${kind}|${jobId}|${terminalState}`;
        if (!notificationPolicy.shouldEmit(key, signature, BACKFILL_TOAST_THROTTLE_MS)) {
            return false;
        }
        notify(type, formatTerminalBackfillMessage(kind, status.message, fallbackText));
        return true;
    }

    // Every result of an action on this page is told once, as a notification. The save's own
    // problems are the exception: they stay in the save bar beside the fields they concern.
    function notify(type: 'success' | 'error', text: string): void {
        const key = `${type}:${text}`;
        const now = Date.now();
        if (key === lastFeedbackKey && (now - lastFeedbackAt) < 1200) return;
        lastFeedbackKey = key;
        lastFeedbackAt = now;
        if (type === 'success') toastStore.success(text);
        else toastStore.error(text);
    }

    function handleActionFeedback(type: 'success' | 'error', text: string) {
        notify(type, text);
    }

    // Every saved setting the draft would change, named as the save sends it. One list drives the
    // save bar's count and tabs, the leave warning and Discard, so they can never disagree.
    const changedSettingFields = $derived.by((): string[] => {
        const s = settingsStore.settings;
        if (!s) {
            return [];
        }

        const checks = [
            { field: 'frigate_url', draft: frigateUrl, saved: s.frigate_url },
            { field: 'frigate_ingest_labels', draft: frigateIngestLabels, saved: (s.frigate_ingest_labels ?? ['bird']).join(', ') },
            { field: 'frigate_external_url', draft: frigateExternalUrl, saved: s.frigate_external_url || '' },
            { field: 'mqtt_server', draft: mqttServer, saved: s.mqtt_server },
            { field: 'mqtt_port', draft: mqttPort, saved: s.mqtt_port },
            { field: 'mqtt_auth', draft: mqttAuth, saved: s.mqtt_auth },
            { field: 'mqtt_username', draft: mqttUsername, saved: s.mqtt_username || '' },
            { field: 'mqtt_password', draft: mqttPassword, saved: normalizeSecret(s.mqtt_password) },
            { field: 'audio_topic', draft: audioTopic, saved: s.audio_topic || 'birdnet/text' },
            { field: 'refill_topic', draft: refillTopic, saved: s.refill_topic ?? '' },
            { field: 'audio_buffer_hours', draft: audioBufferHours, saved: s.audio_buffer_hours ?? 24 },
            { field: 'audio_correlation_window_seconds', draft: audioCorrelationWindowSeconds, saved: s.audio_correlation_window_seconds ?? 300 },
            { field: 'birdnet_enabled', draft: birdnetEnabled, saved: s.birdnet_enabled ?? true },
            { field: 'birdnet_url', draft: birdnetUrl, saved: s.birdnet_url || '' },
            { field: 'birdnet_external_url', draft: birdnetExternalUrl, saved: s.birdnet_external_url || '' },
            { field: 'classification_image_source', draft: classificationImageSource, saved: s.classification_image_source ?? 'frigate_snapshot' },
            { field: 'recording_frame_delay_seconds', draft: recordingFrameDelaySeconds, saved: s.recording_frame_delay_seconds ?? 12 },
            { field: 'clips_enabled', draft: clipsEnabled, saved: s.clips_enabled ?? true },
            { field: 'recording_clip_enabled', draft: recordingClipEnabled, saved: s.recording_clip_enabled ?? false },
            { field: 'recording_clip_before_seconds', draft: recordingClipBeforeSeconds, saved: s.recording_clip_before_seconds ?? 30 },
            { field: 'recording_clip_after_seconds', draft: recordingClipAfterSeconds, saved: s.recording_clip_after_seconds ?? 90 },
            { field: 'classification_threshold', draft: threshold, saved: s.classification_threshold },
            { field: 'trust_frigate_sublabel', draft: trustFrigateSublabel, saved: s.trust_frigate_sublabel ?? true },
            { field: 'write_frigate_sublabel', draft: writeFrigateSublabel, saved: s.write_frigate_sublabel ?? true },
            { field: 'personalized_rerank_enabled', draft: personalizedRerankEnabled, saved: s.personalized_rerank_enabled ?? false },
            { field: 'visit_gap_seconds', draft: visitGapSeconds, saved: s.visit_gap_seconds ?? 60 },
            { field: 'range_filter_enabled', draft: rangeFilterEnabled, saved: s.range_filter_enabled ?? false },
            { field: 'range_filter_region_level', draft: rangeFilterRegionLevel, saved: s.range_filter_region_level ?? 'county' },
            { field: 'auto_video_classification', draft: autoVideoClassification, saved: s.auto_video_classification ?? false },
            { field: 'video_classification_delay', draft: videoClassificationDelay, saved: s.video_classification_delay ?? 30 },
            { field: 'video_classification_max_retries', draft: videoClassificationMaxRetries, saved: s.video_classification_max_retries ?? 3 },
            { field: 'video_classification_frames', draft: videoClassificationFrames, saved: s.video_classification_frames ?? 15 },
            { field: 'image_execution_mode', draft: imageExecutionMode, saved: s.image_execution_mode ?? 'subprocess' },
            { field: 'strict_non_finite_output', draft: strictNonFiniteOutput, saved: s.strict_non_finite_output ?? true },
            { field: 'beta_garden_animals', draft: betaGardenAnimals, saved: s.beta_garden_animals ?? false },
            { field: 'inference_provider', draft: inferenceProvider, saved: parseInferenceProvider(s.inference_provider) ?? 'auto' },
            { field: 'cameras', draft: JSON.stringify(selectedCameras), saved: JSON.stringify(s.cameras || []) },
            { field: 'retention_days', draft: retentionDays, saved: s.retention_days || 0 },
            { field: 'maintenance_max_concurrent', draft: maintenanceMaxConcurrent, saved: s.maintenance_max_concurrent ?? 1 },
            { field: 'frigate_missing_behavior', draft: frigateMissingBehavior, saved: normalizeFrigateMissingBehavior(s.frigate_missing_behavior) },
            {
                field: 'auto_purge_missing_clips',
                draft: autoPurgeMissingClips || autoPurgeMissingSnapshots,
                saved: (s.auto_purge_missing_clips ?? false) || (s.auto_purge_missing_snapshots ?? false)
            },
            { field: 'auto_analyze_unknowns', draft: autoAnalyzeUnknowns, saved: s.auto_analyze_unknowns ?? false },
            { field: 'auto_analyze_unknowns_time', draft: autoAnalyzeUnknownsTime, saved: s.auto_analyze_unknowns_time ?? DEFAULT_ANALYSIS_TIME },
            { field: 'blocked_labels', draft: JSON.stringify(blockedLabels), saved: JSON.stringify(blockedLabelsBaseline) },
            { field: 'blocked_species', draft: JSON.stringify(blockedSpecies), saved: JSON.stringify(blockedSpeciesBaseline) },
            { field: 'held_species', draft: JSON.stringify(heldSpecies), saved: JSON.stringify(heldSpeciesBaseline) },
            { field: 'notify_on_held_species', draft: notifyOnHeldSpecies, saved: s.notify_on_held_species ?? false },
            { field: 'media_cache_clips', draft: cacheClips, saved: s.media_cache_clips ?? false },
            { field: 'media_cache_high_quality_event_snapshots', draft: cacheHighQualityEventSnapshots, saved: s.media_cache_high_quality_event_snapshots ?? false },
            { field: 'media_cache_high_quality_event_snapshot_jpeg_quality', draft: cacheHighQualityEventSnapshotJpegQuality, saved: s.media_cache_high_quality_event_snapshot_jpeg_quality ?? 90 },
            { field: 'media_cache_retention_days', draft: cacheRetentionDays, saved: s.media_cache_retention_days ?? 0 },
            { field: 'media_cache_per_species_maximum', draft: cachePerSpeciesMaximum, saved: s.media_cache_per_species_maximum ?? 0 },
            { field: 'media_cache_max_size_mb', draft: cacheMaxSizeMb, saved: s.media_cache_max_size_mb ?? 0 },
            { field: 'media_cache_automatic_multi_bird_scan', draft: cacheAutomaticMultiBirdScan, saved: s.media_cache_automatic_multi_bird_scan ?? false },
            { field: 'media_cache_bird_scan_mode', draft: cacheBirdScanMode, saved: s.media_cache_bird_scan_mode ?? 'intensive' },
            { field: 'media_cache_per_species_minimum', draft: cachePerSpeciesMinimum, saved: s.media_cache_per_species_minimum ?? 0 },
            { field: 'birdweather_enabled', draft: birdweatherEnabled, saved: s.birdweather_enabled ?? false },
            { field: 'birdweather_station_token', draft: birdweatherStationToken, saved: normalizeSecret(s.birdweather_station_token) },
            { field: 'ha_weather_enabled', draft: haWeatherEnabled, saved: s.ha_weather_enabled ?? false },
            { field: 'ha_weather_base_url', draft: haWeatherBaseUrl, saved: s.ha_weather_base_url ?? '' },
            { field: 'ha_weather_access_token', draft: haWeatherAccessToken, saved: normalizeSecret(s.ha_weather_access_token) },
            { field: 'ha_weather_entity', draft: haWeatherEntity, saved: s.ha_weather_entity ?? '' },
            { field: 'ha_weather_temperature_entity', draft: haWeatherTemperatureEntity, saved: s.ha_weather_temperature_entity ?? '' },
            { field: 'ha_weather_wind_speed_entity', draft: haWeatherWindSpeedEntity, saved: s.ha_weather_wind_speed_entity ?? '' },
            { field: 'ha_weather_wind_direction_entity', draft: haWeatherWindDirectionEntity, saved: s.ha_weather_wind_direction_entity ?? '' },
            { field: 'ha_weather_cloud_cover_entity', draft: haWeatherCloudCoverEntity, saved: s.ha_weather_cloud_cover_entity ?? '' },
            { field: 'ha_weather_precipitation_entity', draft: haWeatherPrecipitationEntity, saved: s.ha_weather_precipitation_entity ?? '' },
            { field: 'ha_weather_rain_entity', draft: haWeatherRainEntity, saved: s.ha_weather_rain_entity ?? '' },
            { field: 'ha_weather_snowfall_entity', draft: haWeatherSnowfallEntity, saved: s.ha_weather_snowfall_entity ?? '' },
            { field: 'ha_weather_illuminance_entity', draft: haWeatherIlluminanceEntity, saved: s.ha_weather_illuminance_entity ?? '' },
            { field: 'ebird_enabled', draft: ebirdEnabled, saved: s.ebird_enabled ?? false },
            { field: 'ebird_api_key', draft: ebirdApiKey, saved: normalizeSecret(s.ebird_api_key) },
            { field: 'ebird_default_radius_km', draft: ebirdDefaultRadiusKm, saved: s.ebird_default_radius_km ?? 25 },
            { field: 'ebird_default_days_back', draft: ebirdDefaultDaysBack, saved: s.ebird_default_days_back ?? 14 },
            { field: 'ebird_max_results', draft: ebirdMaxResults, saved: s.ebird_max_results ?? 25 },
            { field: 'ebird_locale', draft: ebirdLocale, saved: s.ebird_locale ?? 'en' },
            { field: 'inaturalist_enabled', draft: inaturalistEnabled, saved: s.inaturalist_enabled ?? false },
            { field: 'inaturalist_client_id', draft: inaturalistClientId, saved: normalizeSecret(s.inaturalist_client_id) },
            { field: 'inaturalist_client_secret', draft: inaturalistClientSecret, saved: normalizeSecret(s.inaturalist_client_secret) },
            { field: 'inaturalist_default_latitude', draft: inaturalistDefaultLat, saved: s.inaturalist_default_latitude ?? null },
            { field: 'inaturalist_default_longitude', draft: inaturalistDefaultLon, saved: s.inaturalist_default_longitude ?? null },
            { field: 'inaturalist_default_place_guess', draft: inaturalistDefaultPlace, saved: s.inaturalist_default_place_guess ?? '' },
            { field: 'camera_audio_mapping', draft: JSON.stringify(cameraAudioMapping), saved: JSON.stringify(s.camera_audio_mapping || {}) },
            { field: 'garden_motion_cameras', draft: JSON.stringify(gardenMotionCameras), saved: JSON.stringify(s.garden_motion_cameras || []) },
            { field: 'garden_cameras', draft: JSON.stringify(gardenCameras), saved: JSON.stringify(s.garden_cameras || []) },
            { field: 'garden_motion_confidence', draft: gardenMotionConfidence, saved: s.garden_motion_confidence ?? 0.5 },
            { field: 'garden_notifications_enabled', draft: gardenNotificationsEnabled, saved: s.garden_notifications_enabled ?? false },
            { field: 'garden_notification_channels', draft: JSON.stringify(gardenNotificationChannels), saved: JSON.stringify(s.garden_notification_channels ?? []) },
            { field: 'garden_notifications_use_bird_channels', draft: gardenNotificationsUseBirdChannels, saved: s.garden_notifications_use_bird_channels ?? true },
            { field: 'garden_notifications_include_photo', draft: gardenNotificationsIncludePhoto, saved: s.garden_notifications_include_photo ?? true },
            { field: 'garden_automatic_naming', draft: gardenAutomaticNaming, saved: s.garden_automatic_naming ?? true },
            { field: 'garden_naming_threshold', draft: gardenNamingThreshold, saved: s.garden_naming_threshold ?? 0.8 },
            { field: 'garden_domestic_birds', draft: JSON.stringify(gardenDomesticBirds), saved: JSON.stringify(s.garden_domestic_birds ?? []) },
            { field: 'garden_labels', draft: JSON.stringify(gardenLabels.split(/[,;\n]+/).map(label => label.trim().toLowerCase()).filter(Boolean)), saved: JSON.stringify(s.garden_labels || ['cat', 'dog']) },
            { field: 'camera_roles', draft: JSON.stringify(cameraRoles), saved: JSON.stringify(s.camera_roles || {}) },
            { field: 'nest_dedupe_minutes', draft: nestDedupeMinutes, saved: s.nest_dedupe_minutes ?? 30 },
            { field: 'classification_min_confidence', draft: minConfidence, saved: s.classification_min_confidence ?? 0.4 },
            { field: 'live_worker_count', draft: liveWorkerCount, saved: s.live_worker_count ?? null },
            { field: 'background_worker_count', draft: backgroundWorkerCount, saved: s.background_worker_count ?? null },
            { field: 'telemetry_enabled', draft: telemetryEnabled, saved: s.telemetry_enabled ?? true },
            { field: 'telemetry_health_enabled', draft: telemetryHealthEnabled, saved: s.telemetry_health_enabled ?? false },
            { field: 'auth_enabled', draft: authEnabled, saved: s.auth_enabled ?? false },
            { field: 'auth_username', draft: authUsername, saved: s.auth_username || 'admin' },
            { field: 'auth_recovery_email', draft: authRecoveryEmail.trim().toLowerCase(), saved: (s.auth_recovery_email || '').trim().toLowerCase() },
            { field: 'auth_sso_google_enabled', draft: authEnabled ? authSsoGoogleEnabled : false, saved: (s.auth_enabled ?? false) ? (s.auth_sso_google_enabled ?? false) : false },
            { field: 'auth_sso_google_client_id', draft: authSsoGoogleClientId.trim(), saved: (s.auth_sso_google_client_id || '').trim() },
            { field: 'auth_sso_google_client_secret', draft: authSsoGoogleClientSecret, saved: normalizeSecret(s.auth_sso_google_client_secret) },
            { field: 'auth_sso_google_allowed_identities', draft: JSON.stringify(parseIdentityList(authSsoGoogleAllowedIdentities)), saved: JSON.stringify(s.auth_sso_google_allowed_identities ?? []) },
            { field: 'auth_sso_github_enabled', draft: authEnabled ? authSsoGithubEnabled : false, saved: (s.auth_enabled ?? false) ? (s.auth_sso_github_enabled ?? false) : false },
            { field: 'auth_sso_github_client_id', draft: authSsoGithubClientId.trim(), saved: (s.auth_sso_github_client_id || '').trim() },
            { field: 'auth_sso_github_client_secret', draft: authSsoGithubClientSecret, saved: normalizeSecret(s.auth_sso_github_client_secret) },
            { field: 'auth_sso_github_allowed_identities', draft: JSON.stringify(parseIdentityList(authSsoGithubAllowedIdentities)), saved: JSON.stringify(s.auth_sso_github_allowed_identities ?? []) },
            { field: 'auth_sso_oidc_enabled', draft: authEnabled ? authSsoOidcEnabled : false, saved: (s.auth_enabled ?? false) ? (s.auth_sso_oidc_enabled ?? false) : false },
            { field: 'auth_sso_oidc_display_name', draft: authSsoOidcDisplayName.trim() || 'OpenID Connect', saved: (s.auth_sso_oidc_display_name || 'OpenID Connect').trim() },
            { field: 'auth_sso_oidc_issuer_url', draft: authSsoOidcIssuerUrl.trim(), saved: (s.auth_sso_oidc_issuer_url || '').trim() },
            { field: 'auth_sso_oidc_client_id', draft: authSsoOidcClientId.trim(), saved: (s.auth_sso_oidc_client_id || '').trim() },
            { field: 'auth_sso_oidc_client_secret', draft: authSsoOidcClearClientSecret ? '__clear__' : authSsoOidcClientSecret, saved: normalizeSecret(s.auth_sso_oidc_client_secret) },
            { field: 'auth_sso_oidc_scopes', draft: authSsoOidcScopes.trim() || 'openid email profile', saved: (s.auth_sso_oidc_scopes || 'openid email profile').trim() },
            { field: 'auth_sso_oidc_group_claim', draft: authSsoOidcGroupClaim.trim() || 'groups', saved: (s.auth_sso_oidc_group_claim || 'groups').trim() },
            { field: 'auth_sso_oidc_allowed_identities', draft: JSON.stringify(parseIdentityList(authSsoOidcAllowedIdentities)), saved: JSON.stringify(s.auth_sso_oidc_allowed_identities ?? []) },
            { field: 'auth_session_expiry_hours', draft: authSessionExpiryHours, saved: s.auth_session_expiry_hours ?? 168 },
            { field: 'trusted_proxy_hosts', draft: JSON.stringify(effectiveTrustedProxyHosts), saved: JSON.stringify(savedTrustedProxyHosts(s.trusted_proxy_hosts)) },
            { field: 'public_access_enabled', draft: publicAccessEnabled, saved: s.public_access_enabled ?? false },
            { field: 'public_access_show_camera_names', draft: publicAccessShowCameraNames, saved: s.public_access_show_camera_names ?? true },
            { field: 'public_access_show_ai_conversation', draft: publicAccessShowAiConversation, saved: s.public_access_show_ai_conversation ?? false },
            { field: 'public_access_allow_clip_downloads', draft: publicAccessAllowClipDownloads, saved: s.public_access_allow_clip_downloads ?? false },
            { field: 'public_access_show_audio', draft: publicAccessShowAudio, saved: s.public_access_show_audio ?? true },
            { field: 'public_access_show_snapshots', draft: publicAccessShowSnapshots, saved: s.public_access_show_snapshots ?? true },
            { field: 'public_access_show_clips', draft: publicAccessShowClips, saved: s.public_access_show_clips ?? true },
            { field: 'public_access_location_precision', draft: publicAccessLocationPrecision, saved: s.public_access_location_precision ?? 'approximate' },
            { field: 'public_access_historical_days_mode', draft: publicAccessHistoricalDaysMode, saved: normalizePublicDaysMode(s.public_access_historical_days_mode) },
            { field: 'public_access_historical_days', draft: publicAccessHistoricalDays, saved: s.public_access_historical_days ?? 7 },
            { field: 'public_access_media_days_mode', draft: publicAccessMediaDaysMode, saved: normalizePublicDaysMode(s.public_access_media_days_mode) },
            { field: 'public_access_media_historical_days', draft: publicAccessMediaHistoricalDays, saved: s.public_access_media_historical_days ?? 7 },
            { field: 'public_access_rate_limit_per_minute', draft: publicAccessRateLimitPerMinute, saved: s.public_access_rate_limit_per_minute ?? 30 },
            { field: 'public_access_external_base_url', draft: publicAccessExternalBaseUrl, saved: s.public_access_external_base_url ?? '' },

            // Notifications
            { field: 'notifications_discord_enabled', draft: discordEnabled, saved: s.notifications_discord_enabled ?? false },
            { field: 'notifications_discord_webhook_url', draft: discordWebhook, saved: normalizeSecret(s.notifications_discord_webhook_url) },
            { field: 'notifications_discord_username', draft: discordUsername, saved: s.notifications_discord_username || 'YA-WAMF' },

            { field: 'notifications_pushover_enabled', draft: pushoverEnabled, saved: s.notifications_pushover_enabled ?? false },
            { field: 'notifications_pushover_user_key', draft: pushoverUser, saved: normalizeSecret(s.notifications_pushover_user_key) },
            { field: 'notifications_pushover_api_token', draft: pushoverToken, saved: normalizeSecret(s.notifications_pushover_api_token) },
            { field: 'notifications_pushover_priority', draft: pushoverPriority, saved: s.notifications_pushover_priority ?? 0 },
            { field: 'notifications_pushover_device', draft: pushoverDevice, saved: s.notifications_pushover_device ?? '' },
            { field: 'notifications_discord_include_snapshot', draft: discordIncludeSnapshot, saved: s.notifications_discord_include_snapshot ?? true },
            { field: 'notifications_pushover_include_snapshot', draft: pushoverIncludeSnapshot, saved: s.notifications_pushover_include_snapshot ?? true },
            { field: 'notifications_telegram_include_snapshot', draft: telegramIncludeSnapshot, saved: s.notifications_telegram_include_snapshot ?? true },

            { field: 'notifications_telegram_enabled', draft: telegramEnabled, saved: s.notifications_telegram_enabled ?? false },
            { field: 'notifications_telegram_bot_token', draft: telegramToken, saved: normalizeSecret(s.notifications_telegram_bot_token) },
            { field: 'notifications_telegram_chat_id', draft: telegramChatId, saved: normalizeSecret(s.notifications_telegram_chat_id) },

            { field: 'notifications_email_enabled', draft: emailEnabled, saved: s.notifications_email_enabled ?? false },
            { field: 'notifications_email_use_oauth', draft: emailUseOAuth, saved: s.notifications_email_use_oauth ?? false },
            { field: 'notifications_email_oauth_provider', draft: emailOAuthProvider || '', saved: s.notifications_email_oauth_provider || '' },
            { field: 'notifications_email_only_on_end', draft: emailOnlyOnEnd, saved: s.notifications_email_only_on_end ?? false },
            { field: 'notifications_email_gmail_client_id', draft: emailGmailClientId, saved: s.notifications_email_gmail_client_id || '' },
            { field: 'notifications_email_gmail_client_secret', draft: emailGmailClientSecret, saved: normalizeSecret(s.notifications_email_gmail_client_secret) },
            { field: 'notifications_email_outlook_client_id', draft: emailOutlookClientId, saved: s.notifications_email_outlook_client_id || '' },
            { field: 'notifications_email_outlook_client_secret', draft: emailOutlookClientSecret, saved: normalizeSecret(s.notifications_email_outlook_client_secret) },
            { field: 'notifications_email_smtp_host', draft: emailSmtpHost, saved: s.notifications_email_smtp_host || '' },
            { field: 'notifications_email_smtp_port', draft: emailSmtpPort, saved: s.notifications_email_smtp_port ?? 587 },
            { field: 'notifications_email_smtp_username', draft: emailSmtpUsername, saved: s.notifications_email_smtp_username || '' },
            { field: 'notifications_email_smtp_password', draft: emailSmtpPassword, saved: normalizeSecret(s.notifications_email_smtp_password) },
            { field: 'notifications_email_smtp_use_tls', draft: emailSmtpUseTls, saved: s.notifications_email_smtp_use_tls ?? true },
            { field: 'notifications_email_from_email', draft: emailFromEmail, saved: s.notifications_email_from_email || '' },
            { field: 'notifications_email_to_email', draft: emailToEmail, saved: s.notifications_email_to_email || '' },
            { field: 'notifications_email_include_snapshot', draft: emailIncludeSnapshot, saved: s.notifications_email_include_snapshot ?? true },
            { field: 'notifications_instance_url', draft: instanceUrl, saved: s.notifications_instance_url || '' },
            { field: 'notifications_link_target', draft: notifyLinkTarget, saved: s.notifications_link_target ?? 'yawamf' },

            { field: 'notification_language', draft: notificationLanguage, saved: s.notification_language ?? 'en' },

            { field: 'notifications_filter_species_mode', draft: filterSpeciesMode, saved: inferNotificationSpeciesMode(s) },
            { field: 'notifications_filter_species_whitelist_structured', draft: JSON.stringify(filterSpeciesEntries), saved: JSON.stringify(notificationSpeciesEntriesForMode(s, inferNotificationSpeciesMode(s))) },
            { field: 'notifications_filter_species_whitelist', draft: JSON.stringify(filterWhitelist), saved: JSON.stringify(inferNotificationSpeciesMode(s) === 'whitelist' ? (s.notifications_filter_species_whitelist || []) : []) },
            { field: 'notifications_filter_min_confidence', draft: filterConfidence, saved: s.notifications_filter_min_confidence ?? 0.7 },
            { field: 'notifications_filter_audio_confirmed_only', draft: filterAudioOnly, saved: s.notifications_filter_audio_confirmed_only ?? false },
            { field: 'notifications_mode', draft: notifyMode, saved: savedNotifyMode(s) },
            { field: 'notifications_notify_on_insert', draft: notifyOnInsert, saved: s.notifications_notify_on_insert ?? true },
            { field: 'notifications_notify_on_update', draft: notifyOnUpdate, saved: s.notifications_notify_on_update ?? false },
            { field: 'notifications_delay_until_video', draft: notifyDelayUntilVideo, saved: s.notifications_delay_until_video ?? false },
            { field: 'notifications_video_fallback_timeout', draft: notifyVideoFallbackTimeout, saved: s.notifications_video_fallback_timeout ?? 45 },
            { field: 'notifications_notification_cooldown_minutes', draft: notifyCooldownMinutes, saved: s.notifications_notification_cooldown_minutes ?? 0 },
            { field: 'notifications_camera_offline_enabled', draft: cameraOfflineEnabled, saved: s.notifications_camera_offline_enabled ?? false },
            { field: 'notifications_camera_offline_grace_seconds', draft: cameraOfflineGraceSeconds, saved: s.notifications_camera_offline_grace_seconds ?? 120 },
            { field: 'notifications_camera_offline_notify_recovery', draft: cameraOfflineNotifyRecovery, saved: s.notifications_camera_offline_notify_recovery ?? true },

            { field: 'bird_model_region_override', draft: birdModelRegionOverride, saved: resolveBirdModelRegionOverrideFromSettings(s.bird_model_region_override) },
            { field: 'secondary_model_id', draft: secondaryModelId ?? null, saved: s.secondary_model_id ?? null },
            { field: 'secondary_model_idle_unload_seconds', draft: secondaryModelIdleUnloadSeconds, saved: s.secondary_model_idle_unload_seconds ?? 90 },
            { field: 'bird_crop_inference_provider', draft: birdFinderProvider, saved: s.bird_crop_inference_provider ?? 'auto' },
            { field: 'bird_crop_accurate_detector', draft: birdFinder, saved: parseBirdFinder(s.bird_crop_accurate_detector) }
        ];

        return [
            ...changedFields(checks),
            ...(authPassword.length > 0 || authPasswordConfirm.length > 0 ? ['auth_password'] : []),
            ...sectionChangedFields(appearanceSection, appearanceDraft, s),
            ...sectionChangedFields(accessibilitySection, accessibilityDraft, s),
            ...sectionChangedFields(enrichmentSection, enrichmentDraft, s),
            ...sectionChangedFields(aiSection, aiDraft, s),
            ...locationChangedFields({
                current: {
                    latitude: locationLat,
                    longitude: locationLon,
                    state: locationState,
                    country: locationCountry,
                    automatic: locationAuto,
                    weatherUnitSystem: locationWeatherUnitSystem
                },
                stored: s
            })
        ];
    });
    const unsavedSummary = $derived(summarizeUnsaved(changedSettingFields));
    const isDirty = $derived(unsavedSummary.count > 0);

    const standingErrors = $derived(
        fieldErrors.length > 0
            ? standingFieldErrors(fieldErrors, refusedPayload, buildSettingsPayload() as Record<string, unknown>)
                // The size field's value never changes while it is unreadable, so its refusal ends when it reads again.
                .filter((error) => error.field !== 'media_cache_max_size_mb' || cacheMaxSizeInvalid)
            : []
    );
    // Sections holding a refused value, so the navigation can say which need a fix.
    const refusedSections = $derived(
        [...new Set(standingErrors.map((error) => settingsFieldSection(error.field)).filter((section): section is SettingsSection => section !== null))]
    );
    provideSettingsFieldErrors({
        errorFor: (field) => standingErrors.find((error) => error.field === field)
            ?? (draftConflicts.some((conflict) => conflict.field === field)
                ? { field, key: 'settings.save_bar.conflict_field', fallback: 'The saved value changed elsewhere since you edited this. Choose which to keep under Changes waiting to be saved, at the end of this section.', conflict: true }
                : undefined)
    });

    // Closable sections keep their open state here for the visit (see disclosures.svelte.ts).
    const disclosures = new SettingsDisclosures();
    provideSettingsDisclosures(disclosures);

    // On every read of the runtime or the settings: the sections that show a runtime problem open
    // for a new one, stay open while it clears, and stay closed on one the owner dismissed.
    function reportRuntimeProblem(): void {
        disclosures.attend(RUNTIME_PROBLEM_OPENS, runtimeProblemKey(classifierStatus, { videoCircuitOpen, autoVideoClassification }));
    }

    const sectionLabel = (section: SettingsSection): string => $_(`settings.sections.${section}`);
    const unsavedSectionNames = $derived(
        new Intl.ListFormat($locale || 'en', { type: 'conjunction' }).format(unsavedSummary.sections.map(sectionLabel))
    );

    // Leaving Settings with unsaved edits asks first; moving between its sections keeps the draft.
    // Until the form is filled from the saved settings its fields are blanks, not edits, so there is
    // nothing to lose and nothing to ask about.
    onMount(() => unsavedChanges.hold((to) => {
        if (settingsFormLoads === 0 || !isDirty || to.startsWith('/settings')) return null;
        return {
            title: $_('settings.leave.title', { default: 'Leave without saving?' }),
            message: $_('settings.leave.message', {
                values: { count: unsavedSummary.count, tabs: unsavedSectionNames },
                default: '{count, plural, one {# change} other {# changes}} in {tabs} will be lost.'
            }),
            confirmLabel: $_('settings.leave.confirm', { default: 'Leave without saving' }),
            tone: 'danger',
            // Leaves only once the save went through; a refused or conflicting save keeps the page,
            // with its reasons in the save bar.
            alternative: draftConflicts.length > 0 ? undefined : {
                label: $_('settings.leave.save_and_leave', { default: 'Save and leave' }),
                run: async () => {
                    await saveSettings();
                    return !isDirty && saveProblem === null;
                }
            }
        };
    }, () => {
        // Leaving was chosen over the unsaved work, so it is not kept for a return.
        leftOnPurpose = true;
        unsavedDraft.clear();
    }));

    // Back and Forward are never held, so unsaved work leaves with the page and is kept here, in
    // memory, for the return (see unsaved-draft.ts). Secrets are never kept: only which were edited.
    let leftOnPurpose = false;
    let destroyed = false;
    let restoredDraft = $state<{ editedSecrets: string[] } | null>(null);
    const restoredSecretNames = $derived(
        restoredDraft && restoredDraft.editedSecrets.length > 0
            ? new Intl.ListFormat($locale || 'en', { type: 'conjunction' }).format(
                restoredDraft.editedSecrets.map((field) => $_(`settings.secret_fields.${field}`))
            )
            : null
    );

    // Drafted values whose saved value changed elsewhere while Settings was away. They are not
    // applied; each waits for the owner to keep the saved value or their own change.
    let draftConflicts = $state.raw<Array<DraftConflict & { baseline: unknown }>>([]);

    function restoreKeptDraft(): void {
        const saved = settingsStore.settings;
        // A form that could not be loaded shows nothing to edit; the draft waits for a later visit.
        if (!saved || settingsLoadFailed) return;
        const draft = unsavedDraft.take(currentAccessIdentity());
        if (!draft) return;
        const { restore, conflicts } = mergeDraft(draft, saved as unknown as Record<string, unknown>);
        applyFormValues(restore);
        draftConflicts = conflicts.map((conflict) => ({ ...conflict, baseline: draft.baselines[conflict.field] }));
        restoredDraft = { editedSecrets: draft.editedSecrets };
    }

    // Puts values (named as the save sends them) into the form over the saved copy. Values already
    // edited on the form, and any secret typed into it, are kept.
    function applyFormValues(values: Record<string, unknown>): void {
        const saved = settingsStore.settings;
        if (!saved) return;
        const edited = draftFromForm(buildSettingsPayload() as Record<string, unknown>, saved as unknown as Record<string, unknown>, [], 'form')?.values ?? {};
        const merged = { ...edited, ...values };
        const typed = typedSecrets();
        applySavedSettings({ ...saved, ...merged } as SettingsPayload);
        if (Array.isArray(merged.blocked_labels)) blockedLabels = [...(merged.blocked_labels as string[])];
        if (Array.isArray(merged.blocked_species)) blockedSpecies = [...(merged.blocked_species as BlockedSpeciesEntry[])];
        if (Array.isArray(merged.held_species)) heldSpecies = [...(merged.held_species as BlockedSpeciesEntry[])];
        typeSecrets(typed);
    }

    function parseIdentityList(raw: string): string[] {
        return raw.split(/[,;\n]+/).map((entry) => entry.trim()).filter(Boolean);
    }

    const passwordResetEmailReady = $derived(
        emailEnabled && (emailUseOAuth
            ? Boolean(emailOAuthProvider && emailConnectedEmail)
            : Boolean(emailSmtpHost.trim() && emailFromEmail.trim()))
    );
    const ssoBaseUrl = $derived.by(() => {
        for (const candidate of [instanceUrl, publicAccessExternalBaseUrl, emailDashboardUrl]) {
            const trimmed = (candidate || '').trim().replace(/\/+$/, '');
            if (/^https?:\/\//i.test(trimmed)) return trimmed;
        }
        return '';
    });

    // The secrets typed into the form. Filling the form from the saved copy clears them, because
    // the server never sends a saved secret back.
    function typedSecrets() {
        return {
            mqttPassword, birdweatherStationToken, haWeatherAccessToken, ebirdApiKey, inaturalistClientId,
            inaturalistClientSecret, discordWebhook, pushoverUser, pushoverToken, telegramToken, telegramChatId,
            emailGmailClientSecret, emailOutlookClientSecret, emailSmtpPassword, authPassword, authPasswordConfirm,
            authSsoGoogleClientSecret, authSsoGithubClientSecret, authSsoOidcClientSecret,
            llmApiKey: aiDraft.llmApiKey
        };
    }

    type TypedSecrets = ReturnType<typeof typedSecrets>;
    const NO_SECRETS: TypedSecrets = {
        mqttPassword: '', birdweatherStationToken: '', haWeatherAccessToken: '', ebirdApiKey: '', inaturalistClientId: '',
        inaturalistClientSecret: '', discordWebhook: '', pushoverUser: '', pushoverToken: '', telegramToken: '', telegramChatId: '',
        emailGmailClientSecret: '', emailOutlookClientSecret: '', emailSmtpPassword: '', authPassword: '', authPasswordConfirm: '',
        authSsoGoogleClientSecret: '', authSsoGithubClientSecret: '', authSsoOidcClientSecret: '',
        llmApiKey: ''
    };

    function typeSecrets(typed: TypedSecrets): void {
        ({
            mqttPassword, birdweatherStationToken, haWeatherAccessToken, ebirdApiKey, inaturalistClientId,
            inaturalistClientSecret, discordWebhook, pushoverUser, pushoverToken, telegramToken, telegramChatId,
            emailGmailClientSecret, emailOutlookClientSecret, emailSmtpPassword, authPassword, authPasswordConfirm,
            authSsoGoogleClientSecret, authSsoGithubClientSecret, authSsoOidcClientSecret
        } = typed);
        if (typed.llmApiKey) aiDraft = editAiDraft(aiDraft, { llmApiKey: typed.llmApiKey });
    }

    /** The form at one moment, to tell which edits came after it. */
    interface FormMoment {
        fields: SettingsUpdate;
        lists: BlockedLists;
        secrets: TypedSecrets;
    }

    const formNow = (): FormMoment => ({
        fields: buildSettingsPayload(),
        lists: { labels: [...blockedLabels], species: [...blockedSpecies], held: [...heldSpecies] },
        secrets: typedSecrets()
    });

    // The form as the saved settings last filled it. A save sends what differs from this.
    let formAsFilled: SettingsUpdate = {};

    const editsToSave = (): SettingsUpdate => editedFields(
        buildSettingsPayload() as Record<string, unknown>,
        formAsFilled as Record<string, unknown>,
        (settingsStore.settings ?? {}) as unknown as Record<string, unknown>
    ) as SettingsUpdate;

    /** Takes in what something else saved, so the form is measured against it from now on. */
    function adoptSaved(saved: Partial<SettingsPayload>, write: () => void): void {
        const fields = (): Record<string, unknown> => buildSettingsPayload() as Record<string, unknown>;
        const before = fields();
        write();
        formAsFilled = filledAfterAdopting(formAsFilled as Record<string, unknown>, before, fields(), saved) as SettingsUpdate;
        settingsStore.patch(saved);
    }

    // Fills the form from a fresh read and puts back every edit made since `since`.
    function refillKeepingEdits(settings: SettingsPayload, read: BlockedListsRead | null, since: FormMoment): void {
        const now = formNow();
        const fields = now.fields as Record<string, unknown>;
        const edits = withCompanions(changedSince(fields, since.fields as Record<string, unknown>), fields);
        // Put back below, so the form still shows which secrets are saved.
        for (const field of SECRET_FIELDS) delete edits[field];
        const secrets = Object.fromEntries(
            Object.entries(now.secrets).map(([name, value]) => [name, value === since.secrets[name as keyof TypedSecrets] ? '' : value])
        ) as TypedSecrets;
        // Half a typed pair would read as a mismatch.
        if (secrets.authPassword || secrets.authPasswordConfirm) {
            secrets.authPassword = now.secrets.authPassword;
            secrets.authPasswordConfirm = now.secrets.authPasswordConfirm;
        }
        applySavedSettings(settings);
        formAsFilled = buildSettingsPayload();
        applySavedSettings({ ...settings, ...edits } as SettingsPayload);
        typeSecrets(secrets);
        if (read) showBlockedLists(read);
        const lists = read ? replayListEdits(since.lists, now.lists, read.form) : now.lists;
        blockedLabels = lists.labels;
        blockedSpecies = lists.species;
        heldSpecies = lists.held;
    }

    function fieldLabelWithSection(field: string): string {
        const place = settingsFieldPlace(field);
        const section = settingsFieldSection(field);
        const label = place ? $_(place.labelKey) : $_('settings.save_bar.other_field', { default: 'Another setting' });
        // The same label can appear in two sections ("Port"), so the section is named with it.
        return section ? `${label} (${sectionLabel(section)})` : label;
    }

    function keepSavedValue(field: string): void {
        draftConflicts = draftConflicts.filter((conflict) => conflict.field !== field);
    }

    function keepMyChange(field: string): void {
        const conflict = draftConflicts.find((entry) => entry.field === field);
        if (!conflict) return;
        applyFormValues({ [field]: conflict.mine });
        draftConflicts = draftConflicts.filter((entry) => entry.field !== field);
    }

    function forgetKeptDraft(): void {
        restoredDraft = null;
        draftConflicts = [];
        unsavedDraft.clear();
    }

    // A reload or a closed tab cannot use the in-app question; the browser asks its own.
    $effect(() => {
        if (!isDirty) return;
        const keepUnsavedWork = (event: BeforeUnloadEvent) => {
            event.preventDefault();
            event.returnValue = '';
        };
        window.addEventListener('beforeunload', keepUnsavedWork);
        return () => window.removeEventListener('beforeunload', keepUnsavedWork);
    });

    let classifierStatus = $state<ClassifierStatus | null>(null);
    let downloadingModel = $state(false);

    let maintenanceStats = $state<MaintenanceStats | null>(null);
    // Shortening retention deletes history at the next cleanup, so the count is read from the
    // server (read-only) before saving, for the note under the picker and the confirmation.
    const savedRetentionDays = $derived(settingsStore.settings ? (settingsStore.settings.retention_days || 0) : null);
    const retentionShrinking = $derived(savedRetentionDays !== null && retentionShrinks(savedRetentionDays, retentionDays));
    let retentionPreview = $state<{ days: number; count: number | null; counting: boolean } | null>(null);
    const retentionNote = $derived(
        retentionShrinking && retentionPreview?.days === retentionDays
            ? retentionDeletionText(retentionPreview.days, retentionPreview.count, retentionPreview.counting)
            : null
    );
    let cleaningUp = $state(false);
    let clearingFavorites = $state(false);
    let purgingMissingMedia = $state(false);
    let timezoneRepairPreview = $state<TimezoneRepairPreview | null>(null);
    let previewingTimezoneRepair = $state(false);
    let applyingTimezoneRepair = $state(false);

    // Media cache state
    let cacheClips = $state(false);
    let cacheHighQualityEventSnapshots = $state(false);
    let cacheHighQualityEventSnapshotJpegQuality = $state(90);
    let cacheRetentionDays = $state(0);
    let cachePerSpeciesMaximum = $state<number>(0);
    let cacheMaxSizeMb = $state<number>(0);
    let cacheMaxSizeInvalid = $state(false);
    let cacheAutomaticMultiBirdScan = $state(false);
    let cacheBirdScanMode = $state<'standard' | 'intensive'>('intensive');
    let cachePerSpeciesMinimum = $state(0);
    let cacheStats = $state<CacheStats | null>(null);
    let cacheStatsError = $state(false);
    let cacheStatsLoading = $state(false);
    let cleaningCache = $state(false);

    // Backfill state
    let backfillDateRange = $state<'day' | 'week' | 'month' | 'custom'>('week');
    let backfillStartDate = $state('');
    let backfillEndDate = $state('');
    let backfilling = $state(false);
    let backfillResult = $state<BackfillResult | null>(null);
    let backfillJob = $state<BackfillJobStatus | null>(null);
    let backfillTotalJobId = $state<string | null>(null);
    let backfillTotal = $state(0);
    let weatherBackfilling = $state(false);
    let weatherBackfillResult = $state<WeatherBackfillResult | null>(null);
    let weatherBackfillJob = $state<BackfillJobStatus | null>(null);
    let weatherBackfillTotalJobId = $state<string | null>(null);
    let weatherBackfillTotal = $state(0);
    let backfillPollInterval: ReturnType<typeof setInterval> | null = null;
    let backfillStatusLoading = false;
    let resettingDatabase = $state(false);
    let clearingFeedbackSource = $state<FeedbackClearSource | null>(null);
    const clearingFeedback = $derived(clearingFeedbackSource !== null);
    let exportingConfigBackup = $state(false);
    let importingConfigBackup = $state(false);
    let configImportFeedback = $state.raw<ConfigBackupImportResult | null>(keptImportNotes.read());
    let analysisTotal = $state(0);
    let analysisStatus = $state<AnalysisStatus | null>(null);

    // The open section, derived from the route so /settings/<section> deep links survive reload.
    let activeSection = $derived<SettingsSection>(settingsSectionFromRoute(currentRoute));

    const parseDateOnly = (value: string): Date | null => {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
        if (!match) return null;
        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        const date = new Date(year, month - 1, day);
        if (
            date.getFullYear() !== year
            || date.getMonth() !== month - 1
            || date.getDate() !== day
        ) {
            return null;
        }
        date.setHours(0, 0, 0, 0);
        return date;
    };

    const validateBackfillCustomRange = (
        dateRange: 'day' | 'week' | 'month' | 'custom',
        startDate: string,
        endDate: string
    ): string | null => {
        if (dateRange !== 'custom') return null;
        if (!startDate || !endDate) {
            return $_('settings.data.backfill_validation_select_both', { default: 'Select both start and end dates.' });
        }

        const start = parseDateOnly(startDate);
        const end = parseDateOnly(endDate);
        if (!start || !end) {
            return $_('settings.data.backfill_validation_invalid', { default: 'Enter a valid date range.' });
        }

        const today = new Date();
        today.setHours(0, 0, 0, 0);
        if (start > today || end > today) {
            return $_('settings.data.backfill_validation_future', { default: 'Future dates are not allowed.' });
        }
        if (start > end) {
            return $_('settings.data.backfill_validation_order', { default: 'Start date must be before or equal to end date.' });
        }
        return null;
    };

    let backfillCustomError = $derived(validateBackfillCustomRange(backfillDateRange, backfillStartDate, backfillEndDate));
    let backfillCustomValid = $derived(backfillDateRange !== 'custom' || !backfillCustomError);

    $effect(() => {
        currentTheme = themeStore.theme;
    });

    onMount(() => subscribeSettingsUpdates(reconcileLocalSettingsUpdate));

    // The defaults for everyone being edited show on this device while Settings is open, read from
    // the draft against the saved copy, so Discard, a restored draft or closing More options keeps
    // the look in step with what is pending; leaving Settings disconnects it. Until the form has
    // been filled the draft holds placeholders, so nothing is previewed against them.
    let accessibilityFormFilled = $state(false);
    onMount(() => accessibilityPreview.connect(() => ({
        draft: accessibilityDraft,
        saved: accessibilityFormFilled && settingsStore.settings ? accessibilitySection.decode(settingsStore.settings) : null
    })));

    onMount(async () => {
        // Guests should never load the Settings view or call /api/settings.
        if (!authStore.showSettings) {
            authStore.requestLogin();
            return;
        }

        // Settings route canonicalisation lives in a reactive $effect below so it
        // also self-heals after popstate / back-button to non-canonical URLs.

            // The shell has usually just read the settings; opening this page joins that read,
            // unless a kept draft waits: that is compared with a fresh read, never an older copy.
            // The form is read on its own: no tab's helper data holds it up. Backfill status is read
            // by the Data tab, or followed from the pushed jobs while one runs (below).
            await loadSettings(false, !unsavedDraft.pendingFor(currentAccessIdentity()));
        // A quick Back can leave before the read returns; a page already gone must not take the draft.
        if (!destroyed) restoreKeptDraft();

        // Taxonomy status for Maintenance is read by the activeSection $effect below.
    });

    // Each operational reading belongs to the sections that show it, so opening Display does not ask
    // Frigate, the classifier, storage and the repair jobs. A section's readings are taken the first
    // time it opens in this visit; the page's own refresh and the actions in a section read them again.
    type SectionReading = 'cameras' | 'classifier' | 'storage' | 'cache' | 'version' | 'recordingClips' | 'audioSources' | 'backfill';
    const READINGS_BY_SECTION: Partial<Record<SettingsSection, readonly SectionReading[]>> = {
        // BirdNET-Go's sources are read when its mapping is shown (audioSourcesShown below), not here.
        cameras: ['cameras', 'recordingClips'],
        // Models reads the classifier itself, when the pushed model revision moves.
        // BirdNET-Go's mapping names the cameras Frigate has.
        integrations: ['cameras'],
        // Telemetry names the running version.
        access: ['version'],
        storage: ['classifier', 'storage', 'cache', 'backfill']
    };
    const readingsTaken = new Set<SectionReading>();

    /** The open section's helper reads; aborted when the section or the page closes. */
    let sectionReadings: AbortController | null = null;

    async function takeReading(reading: SectionReading, signal?: AbortSignal): Promise<void> {
        switch (reading) {
            case 'cameras': return loadCameras();
            case 'classifier': await loadClassifierStatus(); return;
            case 'storage': return loadMaintenanceStats();
            case 'cache': return loadCacheStats();
            case 'version': return loadVersion();
            case 'recordingClips': return loadRecordingClipCapability(signal);
            case 'audioSources': return loadBirdnetSources(signal);
            case 'backfill': return loadBackfillStatus();
        }
    }

    /** The open section's readings again, for the page's own refresh. */
    function rereadSection(section: SettingsSection): Promise<void>[] {
        const readings = [...(READINGS_BY_SECTION[section] ?? []), ...(section === 'integrations' && audioSourcesShown ? ['audioSources' as const] : [])];
        return readings.map((reading) => {
            readingsTaken.add(reading);
            return takeReading(reading, sectionReadings?.signal);
        });
    }

    // What a save can change: the Frigate address behind the cameras and their recording support,
    // and the BirdNET-Go connection behind its sources. Taken again for the open section at once,
    // and for any other section when it opens.
    const SAVE_DEPENDENT_READINGS: readonly SectionReading[] = ['cameras', 'recordingClips', 'audioSources'];

    function rereadAfterSave(): void {
        for (const reading of SAVE_DEPENDENT_READINGS) readingsTaken.delete(reading);
        if (sectionReadings) {
            readForSection(activeSection, sectionReadings.signal);
            if (audioSourcesShown) readOnce('audioSources', sectionReadings.signal);
        }
    }

    // BirdNET-Go's sources map its microphones to the cameras, under its advanced options in
    // Integrations and only while audio is on. They are read the first time that is shown in this visit,
    // not every time the section opens, so an install without BirdNET-Go never asks for them.
    const BIRDNET_MAPPING_DISCLOSURE = 'integrations-birdnet-advanced';
    const audioSourcesShown = $derived(
        activeSection === 'integrations' && disclosures.isOpen(BIRDNET_MAPPING_DISCLOSURE) === true && birdnetEnabled
    );
    $effect(() => {
        if (!audioSourcesShown || !authStore.showSettings) return;
        untrack(() => {
            if (sectionReadings) readOnce('audioSources', sectionReadings.signal);
        });
    });

    // A backfill started here or elsewhere is followed while it runs, in whichever section is open,
    // so its end is announced wherever you are. The pushed jobs say when one is running; an idle
    // visual-preferences section asks nothing about jobs.
    const backfillRunningOnServer = $derived(
        (systemStatusStore.snapshot?.jobs.items ?? []).some(
            (job) => (job.kind === 'backfill' || job.kind === 'weather_backfill') && job.status === 'running'
        )
    );
    $effect(() => {
        if (!backfillRunningOnServer || !authStore.showSettings) return;
        untrack(() => {
            if (!backfillPollInterval) startBackfillPolling();
        });
    });

    function readForSection(section: SettingsSection, signal: AbortSignal): void {
        for (const reading of READINGS_BY_SECTION[section] ?? []) readOnce(reading, signal);
    }

    function readOnce(reading: SectionReading, signal: AbortSignal): void {
        if (readingsTaken.has(reading)) return;
        readingsTaken.add(reading);
        // A reading cancelled by leaving was not taken: the section reads it again when it reopens.
        void takeReading(reading, signal).finally(() => {
            if (signal.aborted) readingsTaken.delete(reading);
        });
    }

    $effect(() => {
        const section = activeSection;
        if (!authStore.showSettings) return;
        const controller = new AbortController();
        sectionReadings = controller;
        untrack(() => readForSection(section, controller.signal));
        return () => {
            controller.abort();
            if (sectionReadings === controller) sectionReadings = null;
        };
    });

    $effect(() => {
        if (isDirty) return;
        return pageRefreshAction.register(async () => {
            // A section that shows the classifier reads it with its own readings; it is read once either way.
            const sectionReadsClassifier = (READINGS_BY_SECTION[activeSection] ?? []).includes('classifier');
            await Promise.all([loadSettings(), ...(sectionReadsClassifier ? [] : [loadClassifierStatus()]), ...rereadSection(activeSection)]);
        });
    });

    // A harness can finish in another tab, and isolated workers can start after
    // the completion response. Models reads the runtime once when its section opens, then
    // again whenever the pushed model revision moves (a revision arriving during a
    // read queues one more), so an idle Models part asks nothing and the form is
    // never touched.
    $effect(() => {
        if (activeSection !== settingsSectionOfPart('models') || !authStore.showSettings) return;
        const follower = followRevisions(
            loadClassifierStatus,
            untrack(() => systemStatusStore.snapshot?.model.revision ?? null)
        );
        follower.start();
        const stopFollowing = systemStatusStore.subscribe((snapshot) => follower.observe(snapshot.model.revision));
        return () => {
            stopFollowing();
            follower.stop();
            classifierStatusRequest += 1;
        };
    });

    $effect(() => {
        const status = analysisQueueStatusStore.analysisStatus;
        if (!status) return;
        untrack(() => applyAnalysisStatus(status));
    });

    function openSection(section: SettingsSection): void {
        const path = settingsSectionPath(section);
        if (onNavigate) onNavigate(path);
        else applyRouteNavigation(toAppPath(path));
    }

    // A section's code arrives after the section is chosen, so a link that lands on one of its fields
    // waits for the field to exist. A part that fails to load shows its own retry; nothing is focused then.
    const FIELD_WAIT_FRAMES = 60;
    async function fieldInOpenedPart(loadPart: () => Promise<unknown>, find: () => HTMLElement | null): Promise<HTMLElement | null> {
        try {
            await loadPart();
        } catch {
            return null;
        }
        for (let frame = 0; frame < FIELD_WAIT_FRAMES; frame += 1) {
            await tick();
            const field = find();
            if (field) return field;
            await new Promise((resolve) => requestAnimationFrame(resolve));
        }
        return null;
    }

    /**
     * Opens the section that holds a part, at that part. The parts above it load first, so it is
     * scrolled to once its place has settled; the first part of a section is the section's top.
     */
    function openPart(part: SettingsPart): void {
        const path = settingsPartPath(part);
        if (onNavigate) onNavigate(path);
        else applyRouteNavigation(toAppPath(path));
        void revealPart(part);
    }

    /**
     * Whether settings come before a part in its section, so landing on it means scrolling past them.
     * What leads a section to say something needs a look (`data-settings-lead`, such as a paused
     * video check) is not passed over: landing on the part below it scrolls to the top instead.
     */
    function settingsBefore(target: HTMLElement): boolean {
        // Judged where the part sits in its section: a part inside More options has the whole first
        // screen before it, even when it is the first thing inside.
        let placed: Element = target;
        while (placed.parentElement && !placed.parentElement.hasAttribute('data-settings-section')) placed = placed.parentElement;
        for (let sibling = placed.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
            if (!sibling.hasAttribute('data-settings-lead')) return true;
        }
        return false;
    }

    // The landing in progress: aborting it ends its wait for the section and its hold on the part.
    let landing: AbortController | null = null;

    function cancelLanding(): void {
        landing?.abort();
        landing = null;
    }

    /** Moves keyboard and screen-reader focus to the part's heading, so the next Tab starts there. */
    function focusLandedPart(target: HTMLElement): void {
        const heading = target.querySelector<HTMLElement>('h3, h4') ?? target;
        if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
        heading.setAttribute('data-settings-landed', '');
        heading.focus({ preventScroll: true });
    }

    async function revealPart(part: SettingsPart): Promise<void> {
        // A newer landing calls this one off, and so do the reader's own scroll, keys or press, and
        // leaving the page (the address effect's cleanup), wherever it has got to.
        cancelLanding();
        const controller = new AbortController();
        landing = controller;
        const calledOff = (): boolean => controller.signal.aborted;
        const stopListening = listenForReaderIntent(() => controller.abort());
        const section = settingsSectionOfPart(part);
        const parts = SETTINGS_SECTION_PARTS[section];
        const find = (): HTMLElement | null => document.querySelector<HTMLElement>(`[data-settings-part="${part}"]`);
        let target: HTMLElement | null = null;
        const sectionRoot = (): Element | null => document.querySelector(`[data-settings-section="${section}"]`);
        try {
            // A part inside More options is shown by opening it first.
            if (settingsPartIsInMore(part)) disclosures.setOpen(settingsMoreId(section), true);
            const above = parts.slice(0, parts.indexOf(part) + 1).map((each) => SETTINGS_PART_LOADERS[each]);
            target = await fieldInOpenedPart(() => Promise.all(above.map((load) => load())), find);
            if (calledOff() || !target) return;
            // A part with nothing but a lead before it is the top of the page, with the section's status
            // and that lead in view.
            if (!settingsBefore(target)) {
                window.scrollTo({ top: 0 });
                focusLandedPart(target);
                return;
            }
            // The parts above are still filling in: the model list, Hardware once the list answers,
            // More options' own parts. Scrolling before they have their answers left the part sliding
            // away under the reader (a layout shift of 0.6 at 1440 px for /settings/beta), so the page
            // waits until the section has its answers and has drawn them, however slow the backend is,
            // for four seconds at most.
            const root = sectionRoot();
            // The page as well as the section: something above the section (the shell's jobs strip) moves
            // the part without changing the section's size.
            if (root) await whenSectionReady({ watch: watchElementSizes(root, document.body), requestsIdle: onRequestsIdle, signal: controller.signal });
            if (calledOff()) return;
            target = find();
            if (!target) return;
            target.scrollIntoView({ block: 'start' });
            focusLandedPart(target);
        } finally {
            stopListening();
        }
        // Anything that still arrives later is followed, so the part stays where it landed until the
        // reader acts, a newer address lands, the page is left, or three seconds have passed. The part's
        // own position is held, not the section's size: in Safari, which keeps no reader's place, the jobs
        // strip appearing above the section moved a landed part 103px without the section changing size.
        const root = sectionRoot();
        if (!root || calledOff()) return;
        const release = holdInPlace({
            watch: watchElementSizes(root, document.body),
            listenForIntent: listenForReaderIntent,
            position: () => (calledOff() ? null : (find()?.getBoundingClientRect().top ?? null)),
            scrollBy: (by) => window.scrollBy({ top: by })
        });
        controller.signal.addEventListener('abort', release, { once: true });
    }

    // The fragment that names a part. The app follows it through navigation, Back and Forward and a
    // fragment followed on the page; a host without that passes it in the route.
    const anchor = $derived(currentHash ?? (currentRoute?.includes('#') ? currentRoute.slice(currentRoute.indexOf('#')) : ''));

    // An address that names a part (a former tab's link, redirected here, or one part after another
    // within a section) lands on that part.
    // A newer address, or leaving the page, ends a landing still in progress, even one that names no
    // part, so an older landing never pulls the page away from where the reader has since gone.
    $effect(() => {
        if (typeof window === 'undefined' || !currentRoute?.startsWith('/settings')) return;
        const part = settingsPartFromAnchor(activeSection, anchor);
        if (part) untrack(() => void revealPart(part));
        return () => untrack(() => cancelLanding());
    });

    // A link from another section lands on the field itself, not the top of its section. A field
    // hidden behind its switch (the key while eBird is off, coordinates while the location is
    // automatic) falls back to that switch, which is the step that reveals it.
    async function openFieldInPart(part: SettingsPart, ...selectors: string[]): Promise<void> {
        openSection(settingsSectionOfPart(part));
        const field = await fieldInOpenedPart(SETTINGS_PART_LOADERS[part], () =>
            selectors.map((selector) => document.querySelector<HTMLElement>(selector)).find(Boolean) ?? null
        );
        field?.scrollIntoView({ block: 'center' });
        field?.focus({ preventScroll: true });
    }
    const openLocationField = (): Promise<void> =>
        openFieldInPart('location', '#location-lat', '[aria-labelledby="setting-location-mode"] input[type="radio"]:not(:checked)');
    const openEbirdField = (): Promise<void> =>
        openFieldInPart('networks', '#ebird-api-key', 'button[aria-labelledby="integration-ebird-title"]');

    // The status column offers each part's test where it is run: the connection test in Cameras &
    // connection, the channel tests in Notifications and BirdNET-Go's in Integrations.
    async function openSectionTest(key: TestedSubsystem): Promise<void> {
        const part: SettingsPart = key === 'notifications' ? 'channels' : key === 'audio' ? 'birdnet' : 'connection';
        openSection(settingsSectionOfPart(part));
        const selector = key === 'notifications'
            ? '[data-settings-test="notifications"]:not([disabled])'
            : `[data-settings-test="${key === 'audio' ? 'audio' : 'connection'}"]`;
        const button = await fieldInOpenedPart(SETTINGS_PART_LOADERS[part], () => document.querySelector<HTMLElement>(selector));
        // No test to run yet: with no channel ready, the channels' heading, where one is set up; with
        // BirdNET-Go switched off on this page, its switch. Focus always moves to where to go on.
        const target = button ?? (key === 'notifications'
            ? document.getElementById(`${NOTIFICATION_CHANNELS_SECTION_ID}-title`)
            : key === 'audio' ? document.querySelector<HTMLElement>('[data-settings-part="birdnet"] button[aria-checked]') : null);
        if (target && !button && !target.matches('button, a, input, select, textarea')) target.setAttribute('tabindex', '-1');
        target?.scrollIntoView({ block: 'center' });
        target?.focus({ preventScroll: true });
    }

    // A test from the status column runs with the values on this page. Its result carries the
    // section's unsaved changes as a signature, so an edit, a Discard or a Save after it retires it.
    function unsavedSignature(key: TestedSubsystem): string {
        const section: SettingsSection = key === 'notifications' ? 'notifications' : key === 'audio' ? 'integrations' : 'cameras';
        const fields = changedSettingFields.filter((field) => settingsFieldSection(field) === section);
        if (fields.length === 0) return '';
        const payload = buildSettingsPayload() as Record<string, unknown>;
        return draftSignature(JSON.stringify(fields.map((field) => [field, payload[field] ?? null])));
    }
    onMount(() => sessionTests.trackDraft(unsavedSignature));

    // Beta features names the Garden cameras but they are chosen in Connection, so the link lands
    // on the camera list itself rather than at the top of a section whose first card is Frigate.
    async function openCameraSettings(): Promise<void> {
        openSection(settingsSectionOfPart('connection'));
        const list = await fieldInOpenedPart(loadConnectionSettings, () => document.getElementById('settings-camera-list'));
        list?.scrollIntoView({ block: 'start' });
        list?.focus({ preventScroll: true });
    }

    // Notifications needs the Frigate public URL for its Frigate links; it is set under Cameras &
    // connection's More options.
    async function openFrigatePublicUrl(): Promise<void> {
        disclosures.setOpen(settingsMoreId('cameras'), true);
        openSection(settingsSectionOfPart('connection'));
        const field = await fieldInOpenedPart(loadConnectionSettings, () => document.getElementById('frigate-external-url'));
        field?.scrollIntoView({ block: 'center' });
        field?.focus({ preventScroll: true });
    }

    // Garden's alerts are set in Notifications, after the channels they send through; Garden's
    // card links straight to them.
    async function openGardenAlerts(): Promise<void> {
        openSection(settingsSectionOfPart('garden-alerts'));
        // The block is drawn at once, but its switch comes with Garden alerts' own code, so the wait
        // is for the switch itself.
        const toggle = await fieldInOpenedPart(
            SETTINGS_PART_LOADERS['garden-alerts'],
            () => document.querySelector<HTMLElement>('[data-garden-alerts] button[aria-checked]')
        );
        document.querySelector<HTMLElement>('[data-garden-alerts]')?.scrollIntoView({ block: 'start' });
        toggle?.focus({ preventScroll: true });
    }

    // Drive taxonomy status from the derived active section so router-driven changes
    // (back/forward, deep links) still flip the lifecycle correctly. Opening the section reads
    // the status once; polling runs only while a repair runs, not every 3 s for as long as
    // the section stays open.
    $effect(() => {
        if (activeSection === settingsSectionOfPart('maintenance')) {
            void loadTaxonomyStatus();
        } else {
            stopTaxonomyPolling();
        }
    });

    // Self-heal non-canonical routes that arrive after mount (popstate from a
    // bookmark to /settings/foo, manual address-bar edit, etc.). canonicalSettingsPath
    // returns null for already-canonical inputs so this is a no-op in steady state.
    // Only the address is followed: navigating reads and writes the route and the unsaved-changes
    // question, which tracked here re-ran this effect until Svelte stopped it.
    $effect(() => {
        if (typeof window === 'undefined') return;
        if (!currentRoute || !currentRoute.startsWith('/settings')) return;
        const canonical = canonicalSettingsPath(currentRoute.replace(/#.*$/, ''), anchor.replace(/^#/, ''));
        if (canonical && canonical !== currentRoute) {
            untrack(() => {
                if (onNavigate) onNavigate(canonical, { replace: true });
                else applyRouteNavigation(toAppPath(canonical), { replace: true });
            });
        }
    });

    onDestroy(() => {
        destroyed = true;
        searchLanding?.abort();
        clearFoundMark();
        clearFoundNote();
        const saved = settingsStore.settings;
        // Only a form this page has filled can hold edits. Left while it still waited for the saved
        // copy (a quick Back while a kept draft waits for a fresh read), its fields are empty
        // defaults, not changes; keeping them would replace the waiting draft with blanks.
        if (!leftOnPurpose && saved && settingsFormLoads > 0 && (isDirty || restoredDraft)) {
            const identity = currentAccessIdentity();
            const draft = draftFromForm(
                buildSettingsPayload() as Record<string, unknown>,
                saved as unknown as Record<string, unknown>,
                [...changedSettingFields, ...(restoredDraft?.editedSecrets ?? [])],
                identity
            ) ?? (identity !== null && draftConflicts.length > 0 ? { identity, values: {}, baselines: {}, editedSecrets: [] } : null);
            // An undecided conflict leaves with its own change and the value it was edited from,
            // so the same question is asked again on return rather than settled silently.
            if (draft) {
                for (const conflict of draftConflicts) {
                    draft.values[conflict.field] = conflict.mine;
                    draft.baselines[conflict.field] = conflict.baseline;
                }
            }
            unsavedDraft.keep(draft);
        }
        // The font and colour preview live outside this page; leaving without saving takes them
        // back to what is saved, as it does for every other unsaved edit.
        if (saved) {
            const { fontTheme, colorTheme } = appearanceSection.decode(saved);
            themeStore.setFontTheme(fontTheme);
            themeStore.setColorTheme(colorTheme);
        }
        stopTaxonomyPolling();
        if (backfillPollInterval) clearInterval(backfillPollInterval);
    });

    function startTaxonomyPolling() {
        if (taxonomyPollInterval) return;
        taxonomyPollInterval = setInterval(() => {
            if (!document.hidden) void loadTaxonomyStatus();
        }, 3000);
    }

    function stopTaxonomyPolling() {
        if (!taxonomyPollInterval) return;
        clearInterval(taxonomyPollInterval);
        taxonomyPollInterval = undefined;
    }

    async function loadTaxonomyStatus() {
        if (taxonomyStatusLoading) return;
        taxonomyStatusLoading = true;
        try {
            taxonomyStatus = await fetchTaxonomyStatus();
            if (taxonomyStatus.is_running) {
                taxonomyAwaitingStartUntil = 0;
                startTaxonomyPolling();
                jobProgressStore.upsertRunning({
                    id: 'taxonomy:sync',
                    kind: 'taxonomy_sync',
                    title: $_('settings.data.taxonomy_title'),
                    message: taxonomyStatus.message || taxonomyStatus.current_item || $_('settings.data.taxonomy_syncing'),
                    current: taxonomyStatus.processed,
                    total: taxonomyStatus.total,
                    source: 'poll'
                });
            } else if (taxonomyStatus.progress_state === 'failed') {
                taxonomyAwaitingStartUntil = 0;
                stopTaxonomyPolling();
                jobProgressStore.markFailed({
                    id: 'taxonomy:sync',
                    kind: 'taxonomy_sync',
                    title: $_('settings.data.taxonomy_title'),
                    message: taxonomyStatus.error || taxonomyStatus.message || $_('settings.data.taxonomy_failed'),
                    current: taxonomyStatus.processed,
                    total: taxonomyStatus.total,
                    source: 'poll'
                });
            } else if (taxonomyStatus.progress_state === 'completed' && taxonomyStatus.processed > 0) {
                taxonomyAwaitingStartUntil = 0;
                stopTaxonomyPolling();
                jobProgressStore.markCompleted({
                    id: 'taxonomy:sync',
                    kind: 'taxonomy_sync',
                    title: $_('settings.data.taxonomy_title'),
                    current: taxonomyStatus.processed,
                    total: taxonomyStatus.total,
                    source: 'poll'
                });
            } else if (Date.now() >= taxonomyAwaitingStartUntil) {
                stopTaxonomyPolling();
                jobProgressStore.closeActiveByPrefix('taxonomy:', 'stale');
            }
        } catch (e) {
            console.error('Failed to load taxonomy status', e);
        } finally {
            taxonomyStatusLoading = false;
        }
    }

    async function loadVersion() {
        try {
            versionInfo = await readVersion();
        } catch (e) {
            console.error('Failed to load version info', e);
        }
    }

    async function handleStartTaxonomySync() {
        if (taxonomyStatus?.is_running) return;
        syncingTaxonomy = true;
        try {
            await startTaxonomySync();
            taxonomyAwaitingStartUntil = Date.now() + TAXONOMY_START_GRACE_MS;
            startTaxonomyPolling();
            await loadTaxonomyStatus();
            notify('success', $_('settings.data.taxonomy_syncing'));
        } catch (e) {
            taxonomyAwaitingStartUntil = 0;
            notify('error', $_('settings.data.taxonomy_sync_error', { values: { error: getErrorMessage(e) } }));
        } finally {
            syncingTaxonomy = false;
        }
    }

    async function handlePreviewTimezoneRepair() {
        previewingTimezoneRepair = true;
        try {
            timezoneRepairPreview = await fetchTimezoneRepairPreview();
            const count = timezoneRepairPreview.summary.repair_candidate_count;
            notify('success', count > 0
                    ? $_('settings.data.timezone_repair_preview_found', {
                        default: '{count, plural, one {# detection can be repaired.} other {# detections can be repaired.}}',
                        values: { count }
                    })
                    : $_('settings.data.timezone_repair_preview_none', {
                        default: 'No safe timezone repairs were found.'
                    }));
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.timezone_repair_error', {
                    default: 'Timezone repair scan failed.'
                }));
        } finally {
            previewingTimezoneRepair = false;
        }
    }

    async function handleApplyTimezoneRepair() {
        const confirmed = await confirmAction({
            title: $_('settings.data.timezone_repair_title', { default: 'Timezone Repair' }),
            message: $_('settings.data.timezone_repair_confirm', {
                default: 'Apply safe timezone repairs to the previewed detections?'
            }),
            confirmLabel: $_('settings.data.timezone_repair_apply_button', { default: 'Apply Timezone Repair' }),
            tone: 'default'
        });
        if (!confirmed) return;

        applyingTimezoneRepair = true;
        try {
            const result = await applyTimezoneRepair();
            timezoneRepairPreview = result.preview;
            notify('success', $_('settings.data.timezone_repair_apply_success', {
                    default: 'Repaired {count, plural, one {# detection} other {# detections}}.',
                    values: { count: result.repaired_count }
                }));
            await loadMaintenanceStats();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.timezone_repair_error', {
                    default: 'Timezone repair failed.'
                }));
        } finally {
            applyingTimezoneRepair = false;
        }
    }

    async function loadMaintenanceStats() {
        try {
            maintenanceStats = await fetchMaintenanceStats();
        } catch (e) {
            console.error('Failed to load maintenance stats', e);
        }
    }

    async function countRetentionDeletions(days: number): Promise<number | null> {
        try {
            return (await fetchMaintenanceStats(days)).preview_detections_to_cleanup ?? null;
        } catch (e) {
            console.error('Failed to count detections for the new retention', e);
            return null;
        }
    }

    $effect(() => {
        if (!retentionShrinking) {
            retentionPreview = null;
            return;
        }
        const days = retentionDays;
        let current = true;
        retentionPreview = { days, count: null, counting: true };
        void countRetentionDeletions(days).then((count) => {
            if (current) retentionPreview = { days, count, counting: false };
        });
        return () => {
            current = false;
        };
    });

    /** What saving `days` of history deletes, worded for the cleanup rule the server applies. */
    function retentionDeletionText(days: number, count: number | null, counting: boolean): string {
        if (counting) {
            return $_('settings.data.retention_shrink_counting', {
                values: { days },
                default: 'Counting the detections older than {days} days…'
            });
        }
        const automatic = maintenanceStats?.automatic_cleanup !== false;
        let consequence: string;
        if (!automatic) {
            consequence = count === null
                ? $_('settings.data.retention_shrink_manual_uncounted', {
                    values: { days },
                    default: 'Automatic cleanup is off, so saving deletes nothing by itself. Purge Old Records would then delete every detection older than {days} days.'
                })
                : $_('settings.data.retention_shrink_manual', {
                    values: { count, days },
                    default: 'Automatic cleanup is off, so saving deletes nothing by itself. Purge Old Records would then delete {count, plural, one {# detection} other {# detections}} older than {days} days.'
                });
        } else {
            consequence = count === null
                ? $_('settings.data.retention_shrink_uncounted', {
                    values: { days },
                    default: 'Saving this permanently deletes every detection older than {days} days at the next cleanup (on restart, then every 24 hours).'
                })
                : $_('settings.data.retention_shrink_note', {
                    values: { count, days },
                    default: 'Saving this permanently deletes {count, plural, one {# detection} other {# detections}} older than {days} days at the next cleanup (on restart, then every 24 hours).'
                });
        }
        const floor = maintenanceStats?.kept_newest_per_species ?? 0;
        const kept = floor > 0
            ? $_('settings.data.retention_shrink_kept_floor', {
                values: { floor },
                default: 'Favourites and the newest {floor, plural, one {# detection} other {# detections}} of each species are kept. Older BirdNET-Go audio and Garden animal records are deleted too.'
            })
            : $_('settings.data.retention_shrink_kept', {
                default: 'Favourites are kept. Older BirdNET-Go audio and Garden animal records are deleted too.'
            });
        return `${consequence} ${kept}`;
    }

    /** Asks before a save that deletes history. False means the owner kept what they have. */
    async function confirmRetentionChange(): Promise<boolean> {
        // A kept draft can be saved from another tab before Data has read the storage figures.
        if (retentionShrinking && maintenanceStats === null) await loadMaintenanceStats();
        if (!retentionShrinking || maintenanceStats?.automatic_cleanup === false) return true;
        const days = retentionDays;
        // Counted again at the moment of asking, so the number is not minutes stale.
        const count = await countRetentionDeletions(days);
        if (count === 0) return true;
        return confirmAction({
            title: $_('settings.data.retention_confirm_title', { default: 'Delete older history?' }),
            message: retentionDeletionText(days, count, false),
            confirmLabel: count === null
                ? $_('settings.data.retention_confirm_uncounted', { default: 'Save and delete older history' })
                : $_('settings.data.retention_confirm_button', {
                    values: { count },
                    default: 'Save and delete {count, plural, one {# detection} other {# detections}}'
                })
        });
    }

    async function handleCleanup() {
        // Deletes history outright, so it asks first like every other destructive action.
        // With unlimited retention the server deletes nothing, so there is nothing to ask.
        const days = maintenanceStats?.retention_days ?? retentionDays;
        if (days > 0) {
            const label = $_('settings.data.purge_button', { default: 'Purge Old Records' });
            const confirmed = await confirmAction({
                title: label,
                message: $_('settings.data.purge_confirm_counting', {
                    values: { days },
                    default: 'Counting the detections older than {days} days…'
                }),
                confirmLabel: label,
                reading: {
                    read: async () => purgeQuestion(days, measuredCount((await fetchMaintenanceStats()).detections_to_cleanup)),
                    unread: purgeQuestion(days, null)
                }
            });
            if (!confirmed) return;
        }
        cleaningUp = true;
        try {
            const result = await runCleanup();
            if (result.status === 'completed') {
                notify('success', $_('settings.data.cleanup_success', { values: { count: result.deleted_count } }));
            } else {
                notify('success', result.message || $_('settings.data.cleanup_none'));
            }
            await loadMaintenanceStats();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.cleanup_error'));
        } finally {
            cleaningUp = false;
        }
    }

    async function handleClearFavorites() {
        const confirmed = await confirmAction({
            title: $_('settings.data.clear_favorites_button', { default: 'Delete All Favorites' }),
            message: $_('settings.data.clear_favorites_confirm', {
                default: 'Remove all favourite markers and their archived photos and clips? The visits stay in history. This cannot be undone.'
            }),
            confirmLabel: $_('settings.data.clear_favorites_button', { default: 'Delete All Favorites' })
        });
        if (!confirmed) return;

        clearingFavorites = true;
        try {
            const result = await clearAllFavorites();
            if ((result.deleted_count ?? 0) > 0) {
                notify('success', $_('settings.data.clear_favorites_success', { values: { count: result.deleted_count } }));
            } else {
                notify('success', result.message || $_('settings.data.clear_favorites_none'));
            }
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.clear_favorites_error'));
        } finally {
            clearingFavorites = false;
        }
    }

    async function handlePurgeMissingMedia() {
        // The scan applies the saved policy, so the question words that one. It cannot count what a
        // delete would remove before the scan has looked, so it says so instead of naming a figure.
        const savedPolicy = normalizeFrigateMissingBehavior(settingsStore.settings?.frigate_missing_behavior);
        const unsavedPolicy = savedPolicy !== frigateMissingBehavior
            ? ` ${$_('settings.data.purge_missing_media_confirm_unsaved', { default: 'Your unsaved choice applies only after Save.' })}`
            : '';
        const confirmed = await confirmAction(savedPolicy === 'delete'
            ? {
                title: $_('settings.data.purge_missing_media', { default: 'Run media integrity scan now' }),
                message: $_('settings.data.purge_missing_media_confirm_delete', {
                    default: 'Visits whose Frigate event, clip or snapshot is gone are deleted from YA-WAMF, with their video, unless YA-WAMF still holds their photo. Those, and favourites, are kept and marked missing. How many of each is not known until the scan has run. A deletion cannot be undone.'
                }) + unsavedPolicy,
                confirmLabel: $_('settings.data.purge_missing_media_delete_button', { default: 'Scan and delete' }),
                tone: 'danger'
            }
            : {
                title: $_('settings.data.purge_missing_media', { default: 'Run media integrity scan now' }),
                message: (savedPolicy === 'keep'
                    ? $_('settings.data.purge_missing_media_confirm_keep', { default: 'Visits whose Frigate event, clip or snapshot is gone are left unchanged. Nothing is deleted.' })
                    : $_('settings.data.purge_missing_media_confirm_mark', { default: 'Visits whose Frigate event, clip or snapshot is gone are marked missing. Their photos and records are kept. Nothing is deleted.' })) + unsavedPolicy,
                confirmLabel: $_('settings.data.purge_missing_media', { default: 'Run media integrity scan now' })
            });
        if (!confirmed) return;

        purgingMissingMedia = true;
        try {
            const result = await purgeMissingMedia();
            notify('success', formatMissingMediaScanResult(result));
            await loadMaintenanceStats();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.cleanup_error'));
        } finally {
            purgingMissingMedia = false;
        }
    }

    function formatMissingMediaScanResult(result: PurgeMissingMediaResult): string {
        return $_('settings.data.purge_missing_scan_success', {
            values: {
                checked: (result.checked ?? 0).toLocaleString(),
                missing: (result.missing ?? 0).toLocaleString(),
                deleted: (result.deleted_count ?? 0).toLocaleString(),
                marked: (result.marked_missing_count ?? 0).toLocaleString(),
                kept: (result.kept_count ?? 0).toLocaleString(),
                restored: (result.cleared_missing_count ?? 0).toLocaleString(),
                errors: (result.errors ?? 0).toLocaleString()
            },
            default: 'Scan complete: checked {checked}, missing {missing}, deleted {deleted}, marked missing {marked}, kept {kept}, restored {restored}. Unable to check {errors}; their saved state was preserved.'
        });
    }

    /** What Purge asks: the count read at the moment of asking, or no number when it could not be read. */
    function purgeQuestion(days: number, count: number | null): ConfirmWording {
        return {
            message: count === null
                ? $_('settings.data.purge_confirm_uncounted', {
                    values: { days },
                    default: "Permanently delete every detection and the BirdNET-Go audio older than {days} days? The number of detections could not be read. Favourites and each species' newest kept captures stay. This cannot be undone."
                })
                : $_('settings.data.purge_confirm', {
                    values: { count, days },
                    default: "Permanently delete {count, plural, one {# detection} other {# detections}} and the BirdNET-Go audio older than {days} days? Favourites and each species' newest kept captures stay. This cannot be undone."
                })
        };
    }

    /**
     * What "Delete all history" asks. A count nobody read is left out, never shown as zero, and a
     * count that changed while the question was open says so before it asks again.
     */
    function resetQuestion(count: number | null, changed = false): ConfirmWording {
        if (count === null) {
            return {
                message: $_('settings.danger.confirm_uncounted', {
                    default: 'Delete all captures, every cached photo and clip, every archived favourite, and the daily totals that keep older Leaderboard history? The number of captures could not be read. This cannot be undone.'
                })
            };
        }
        return {
            message: changed
                ? $_('settings.danger.confirm_changed', {
                    values: { count },
                    default: 'The number of captures changed while this was open. Delete all {count, plural, one {# capture} other {# captures}}, hidden ones included, every cached photo and clip, every archived favourite, and the daily totals that keep older Leaderboard history? This cannot be undone.'
                })
                : $_('settings.danger.confirm', {
                    values: { count },
                    default: 'Delete all {count, plural, one {# capture} other {# captures}}, hidden ones included, every cached photo and clip, every archived favourite, and the daily totals that keep older Leaderboard history? This cannot be undone.'
                })
        };
    }

    async function handleResetDatabase() {
        const title = $_('settings.danger.reset_button', { default: 'Delete all history' });
        const confirmLabel = $_('settings.danger.reset_confirm_button', { default: 'Delete all history permanently' });
        try {
            // The count is the reset's own scope, read when the owner asks, and sent back with the
            // request: the server deletes that number or refuses and reports the new one.
            const result = await resetWithConfirmedCount({
                readCount: async () => measuredCount((await fetchResetPreview()).detection_count),
                ask: async (question) => {
                    const confirmed = await confirmAction(question.kind === 'count'
                        ? {
                            title,
                            message: $_('settings.danger.confirm_counting', { default: 'Counting the detections this would delete…' }),
                            confirmLabel,
                            reading: { read: async () => resetQuestion(await question.read()), unread: resetQuestion(null) }
                        }
                        : { title, message: resetQuestion(question.count, true).message, confirmLabel });
                    if (!confirmed) resettingDatabase = false;
                    return confirmed;
                },
                reset: (expectedCount) => {
                    resettingDatabase = true;
                    toastStore.show($_('settings.danger.resetting'), 'info');
                    return resetDatabase(expectedCount);
                }
            });
            if (result === null) return;
            notify('success', result.message);
            toastStore.success(result.message || title);
            await Promise.all([loadMaintenanceStats(), loadCacheStats(), loadClassifierStatus()]);
        } catch (e) {
            const errorMessage = getErrorMessage(e) || $_('settings.data.reset_error');
            notify('error', errorMessage);
            toastStore.error(errorMessage);
        } finally {
            resettingDatabase = false;
        }
    }

    async function handleClearFeedback(source: FeedbackClearSource = 'all') {
        const label = source === 'video_consensus'
            ? $_('settings.danger.clear_video_feedback_button', { default: 'Delete video learning' })
            : source === 'manual_tag'
                ? $_('settings.danger.clear_owner_feedback_button', { default: 'Delete your corrections' })
                : $_('settings.danger.clear_feedback_button', { default: 'Delete all learning data' });
        const message = source === 'video_consensus'
            ? $_('settings.danger.clear_video_feedback_confirm', {
                default: 'Delete video-taught corrections? Your own manual corrections stay, and captures and photos stay. This cannot be undone.'
            })
            : source === 'manual_tag'
                ? $_('settings.danger.clear_owner_feedback_confirm', {
                    default: 'Delete your manual identification corrections? Video-taught corrections stay, and captures and photos stay. This cannot be undone.'
                })
                : $_('settings.danger.clear_feedback_confirm', {
                    default: "Delete both your identification corrections and video-taught corrections? Scores go back to the model's own, and captures and photos stay. This cannot be undone."
                });
        const confirmed = await confirmAction({
            title: label,
            message,
            confirmLabel: label
        });
        if (!confirmed) {
            return;
        }

        clearingFeedbackSource = source;
        try {
            const result = await clearClassificationFeedback(source);
            const deletedCount = result.deleted_count ?? 0;
            const clearedMessage = source === 'video_consensus'
                ? $_('settings.danger.video_feedback_cleared', {
                    default: 'Deleted {count, plural, =0 {no video-taught corrections} one {# video-taught correction} other {# video-taught corrections}}.',
                    values: { count: deletedCount }
                })
                : source === 'manual_tag'
                    ? $_('settings.danger.owner_feedback_cleared', {
                        default: 'Deleted {count, plural, =0 {no manual corrections} one {# manual correction} other {# manual corrections}}.',
                        values: { count: deletedCount }
                    })
                    : $_('settings.danger.feedback_cleared_count', {
                        default: 'Deleted {count, plural, =0 {no learning entries} one {# learning entry} other {# learning entries}}.',
                        values: { count: deletedCount }
                    });
            notify('success', clearedMessage);
            toastStore.success(clearedMessage);
            await loadClassifierStatus();
        } catch (e) {
            const errorMessage = getErrorMessage(e) || $_('settings.danger.clear_feedback_error', { default: 'Could not delete learning data. Check the server connection and try again.' });
            notify('error', errorMessage);
            toastStore.error(errorMessage);
        } finally {
            clearingFeedbackSource = null;
        }
    }

    async function loadCacheStats() {
        if (cacheStatsLoading) return;
        cacheStatsLoading = true;
        cacheStatsError = false;
        try {
            cacheStats = await fetchCacheStats();
            cacheStatsError = false;
        } catch (e) {
            // Keep any earlier figure rather than replacing it with nothing;
            // DataSettings shows an honest unavailable state, never 0 MB.
            cacheStatsError = true;
            console.error('Failed to load cache stats', e);
        } finally {
            cacheStatsLoading = false;
        }
    }

    async function handleCacheCleanup() {
        // One click once deleted 59 GB here without a word. It asks first now.
        const confirmed = await confirmAction({
            title: $_('settings.data.cache_clear_button', { default: 'Clear Cached Files' }),
            message: $_('settings.data.cache_cleanup_confirm', {
                default: "Delete cached photos and clips older than the retention period, and cached files that no longer belong to a detection? Favourites and each species' newest kept captures stay. This cannot be undone."
            }),
            confirmLabel: $_('settings.data.cache_clear_button', { default: 'Clear Cached Files' })
        });
        if (!confirmed) return;
        cleaningCache = true;
        try {
            const result = await runCacheCleanup();
            if (result.status === 'completed') {
                const freed = result.bytes_freed > 1024 * 1024
                    ? `${(result.bytes_freed / (1024 * 1024)).toFixed(1)} MB`
                    : `${(result.bytes_freed / 1024).toFixed(1)} KB`;
                notify('success', $_('settings.data.cache_cleanup_success', { values: { snapshots: result.snapshots_deleted, clips: result.clips_deleted, freed } }));
            } else {
                notify('success', result.message || $_('settings.data.cleanup_none'));
            }
            await loadCacheStats();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.cache_cleanup_error'));
        } finally {
            cleaningCache = false;
        }
    }

    async function handleBackfill() {
        if (!backfillCustomValid) {
            notify('error', backfillCustomError || $_('settings.data.backfill_error'));
            return;
        }
        backfilling = true;
        backfillResult = null;
        backfillJob = null;
        backfillTotalJobId = null;
        backfillTotal = 0;
        try {
            const job = await startBackfillJob({
                date_range: backfillDateRange,
                start_date: backfillDateRange === 'custom' ? backfillStartDate : undefined,
                end_date: backfillDateRange === 'custom' ? backfillEndDate : undefined
            });
            backfillJob = job;
            const scoped = mergeBackfillTotal(backfillTotalJobId, backfillTotal, job);
            backfillTotalJobId = scoped.jobId;
            backfillTotal = scoped.total;
            startBackfillPolling();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.backfill_error'));
        }
    }

    async function handleWeatherBackfill() {
        if (!backfillCustomValid) {
            notify('error', backfillCustomError || $_('settings.data.weather_backfill_error'));
            return;
        }
        weatherBackfilling = true;
        weatherBackfillResult = null;
        weatherBackfillJob = null;
        weatherBackfillTotalJobId = null;
        weatherBackfillTotal = 0;
        try {
            const job = await startWeatherBackfillJob({
                date_range: backfillDateRange,
                start_date: backfillDateRange === 'custom' ? backfillStartDate : undefined,
                end_date: backfillDateRange === 'custom' ? backfillEndDate : undefined,
                only_missing: true
            });
            weatherBackfillJob = job;
            const scoped = mergeBackfillTotal(weatherBackfillTotalJobId, weatherBackfillTotal, job);
            weatherBackfillTotalJobId = scoped.jobId;
            weatherBackfillTotal = scoped.total;
            startBackfillPolling();
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.weather_backfill_error'));
        }
    }

    async function handleExportConfigBackup(includeSecrets = true) {
        if (includeSecrets) {
            const confirmed = await confirmAction({
                title: $_('settings.data.config_backup_export', { default: 'Export settings' }),
                message: $_('settings.data.config_backup_export_confirm', {
                    default: 'This backup includes passwords, API keys, webhooks, and tokens in plain text. Store it somewhere private?'
                }),
                confirmLabel: $_('settings.data.config_backup_export_confirm_button', { default: 'Export settings' }),
                tone: 'default'
            });
            if (!confirmed) return;
        }

        exportingConfigBackup = true;
        try {
            const { blob, filename } = await exportConfigBackup({ includeSecrets });
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = filename;
            document.body.appendChild(link);
            link.click();
            link.remove();
            URL.revokeObjectURL(url);
            notify(
                'success',
                includeSecrets
                    ? $_('settings.data.config_backup_exported', { default: 'Settings backup exported.' })
                    : $_('settings.data.config_backup_exported_redacted', { default: 'Settings backup exported without secrets.' })
            );
        } catch (e) {
            notify('error', getErrorMessage(e) || $_('settings.data.config_backup_export_error', { default: 'Could not export the settings backup. Try again or check Health for errors.' }));
        } finally {
            exportingConfigBackup = false;
        }
    }

    const MAX_CONFIG_BACKUP_BYTES = 2 * 1024 * 1024;

    function signInAgainMessage(result: ConfigBackupImportResult): string {
        return hasImportNotes(result)
            ? $_('settings.data.config_backup_imported_reauth_notes', {
                values: { section: sectionLabel('storage') },
                default: 'Settings imported. Sign in with the imported account, then read the import notes in Settings, under {section}.'
            })
            : $_('settings.data.config_backup_imported_reauth', {
                default: 'Settings imported. Please sign in with the imported credentials.'
            });
    }

    async function handleImportConfigBackup(file: File) {
        if (file.size > MAX_CONFIG_BACKUP_BYTES) {
            configImportFeedback = null;
            keptImportNotes.keep(null);
            notify('error', $_('settings.data.config_backup_import_error', {
                default: 'Could not import the settings backup. Check the file and try again.'
            }));
            return;
        }
        const confirmed = await confirmAction({
            title: $_('settings.data.config_backup_import', { default: 'Import settings' }),
            message: $_('settings.data.config_backup_import_confirm', {
                default: "Importing this file replaces the current YA-WAMF settings. A full backup also replaces this install's connections, cameras, location and sign-in; if the sign-in changes, everyone is signed out and you will need to sign in again. A file exported without secrets leaves those as they are. Continue?"
            }),
            confirmLabel: $_('settings.data.config_backup_import_confirm_button', { default: 'Replace settings' })
        });
        if (!confirmed) return;

        importingConfigBackup = true;
        configImportFeedback = null;
        keptImportNotes.keep(null);
        try {
            const payload = JSON.parse(await file.text());
            const result = await importConfigBackup(payload);
            configImportFeedback = result;
            keptImportNotes.keep(result);
            fieldErrors = [];
            saveProblem = null;
            forgetKeptDraft();

            if (result.reauth_required) {
                settingsStore.clear();
                notify('success', signInAgainMessage(result));
                await authStore.handleAuthError();
                if (authStore.authRequired && !authStore.isAuthenticated) {
                    authStore.requestLogin();
                }
                return;
            }

            try {
                await authStore.loadStatus();
                if (authStore.authRequired && !authStore.isAuthenticated) {
                    settingsStore.clear();
                    notify('success', signInAgainMessage(result));
                    authStore.requestLogin();
                    return;
                }
                await loadSettings(true, false, true);
                rereadAfterSave();
                await Promise.all([loadMaintenanceStats(), loadCacheStats(), loadClassifierStatus()]);
                notify('success', $_('settings.data.config_backup_imported', {
                    values: { count: result.changed_fields.length },
                    default: 'Settings imported ({count, plural, one {# section changed} other {# sections changed}}).'
                }));
            } catch (refreshError) {
                if (refreshError instanceof ApiRequestError && refreshError.status === 401) {
                    settingsStore.clear();
                    notify('success', signInAgainMessage(result));
                    await authStore.handleAuthError();
                    if (authStore.authRequired && !authStore.isAuthenticated) {
                        authStore.requestLogin();
                    }
                    return;
                }
                throw refreshError;
            }
        } catch (e) {
            const text = e instanceof SyntaxError
                ? $_('settings.data.config_backup_invalid_json', { default: 'The selected file is not valid JSON. Choose an unmodified YA-WAMF backup file.' })
                : getErrorMessage(e) || $_('settings.data.config_backup_import_error', { default: 'Could not import the settings backup. Check the file and try again.' });
            notify('error', text);
        } finally {
            importingConfigBackup = false;
        }
    }

    function startBackfillPolling() {
        if (backfillPollInterval) {
            clearInterval(backfillPollInterval);
        }
        void loadBackfillStatus();
        backfillPollInterval = setInterval(() => {
            if (!document.hidden) void loadBackfillStatus();
        }, 2000);
    }

    async function loadBackfillStatus() {
        if (backfillStatusLoading) return;
        backfillStatusLoading = true;
        try {
            const [detections, weather] = await Promise.all([
                getBackfillStatus('detections'),
                getBackfillStatus('weather')
            ]);

            if (detections) {
                const previousJob = backfillJob;
                backfillJob = detections;
                backfillResult = {
                    status: detections.status,
                    processed: safeCount(detections.processed),
                    new_detections: safeCount(detections.new_detections),
                    updated: safeCount(detections.updated),
                    skipped: safeCount(detections.skipped),
                    errors: safeCount(detections.errors),
                    skipped_reasons: detections.skipped_reasons ?? {},
                    error_reasons: detections.error_reasons ?? {},
                    message: detections.message || ''
                };
                const scoped = mergeBackfillTotal(backfillTotalJobId, backfillTotal, detections);
                backfillTotalJobId = scoped.jobId;
                backfillTotal = scoped.total;
                backfilling = detections.status === 'running';
                if (detections.status === 'completed') {
                    if (emitTerminalBackfillToast('detections', detections, previousJob, 'success', 'Backfill complete')) {
                        await loadMaintenanceStats();
                    }
                } else if (detections.status === 'failed') {
                    emitTerminalBackfillToast('detections', detections, previousJob, 'error', 'Backfill failed');
                }
                reconcileBackfillNotification('detections', detections, scoped.total);
            } else {
                backfillJob = null;
                backfillResult = null;
                backfillTotalJobId = null;
                backfillTotal = 0;
                backfilling = false;
                reconcileBackfillNotification('detections', detections, 0);
            }

            if (weather) {
                const previousJob = weatherBackfillJob;
                weatherBackfillJob = weather;
                weatherBackfillResult = {
                    status: weather.status,
                    processed: safeCount(weather.processed),
                    updated: safeCount(weather.updated),
                    skipped: safeCount(weather.skipped),
                    errors: safeCount(weather.errors),
                    error_reasons: weather.error_reasons ?? {},
                    message: weather.message || ''
                };
                const scoped = mergeBackfillTotal(weatherBackfillTotalJobId, weatherBackfillTotal, weather);
                weatherBackfillTotalJobId = scoped.jobId;
                weatherBackfillTotal = scoped.total;
                weatherBackfilling = weather.status === 'running';
                if (weather.status === 'completed') {
                    emitTerminalBackfillToast('weather', weather, previousJob, 'success', 'Weather backfill complete');
                } else if (weather.status === 'failed') {
                    emitTerminalBackfillToast('weather', weather, previousJob, 'error', 'Weather backfill failed');
                }
                reconcileBackfillNotification('weather', weather, scoped.total);
            } else {
                weatherBackfillJob = null;
                weatherBackfillResult = null;
                weatherBackfillTotalJobId = null;
                weatherBackfillTotal = 0;
                weatherBackfilling = false;
                reconcileBackfillNotification('weather', weather, 0);
            }

            const detectionsDone = !backfillJob || backfillJob.status !== 'running';
            const weatherDone = !weatherBackfillJob || weatherBackfillJob.status !== 'running';
            if (detectionsDone && weatherDone && backfillPollInterval) {
                clearInterval(backfillPollInterval);
                backfillPollInterval = null;
            }
        } catch (e) {
            logger.warn('backfill_status_unread', { message: toErrorMessage(e, 'Failed to load backfill status') });
        } finally {
            backfillStatusLoading = false;
        }
    }

    function applyAnalysisStatus(status: AnalysisStatus): void {
        analysisStatus = status;
        const remaining = status.pending + status.active;
        if (remaining > 0 && (analysisTotal === 0 || analysisTotal < remaining)) {
            analysisTotal = remaining;
        } else if (remaining === 0) {
            analysisTotal = 0;
        }
    }

    // Reads only the live runtime, never the settings form, so a refresh after a
    // compatibility check or a model switch keeps the owner's unsaved edits. The
    // newest request wins, so a slow earlier reply cannot restore a stale provider.
    let classifierStatusRequest = 0;
    let classifierStatusReads = 0;
    // The provider as loadSettings last put it in the form. The shared settings
    // store can be refreshed independently, so it cannot tell whether the form
    // still shows the loaded provider or one the owner has picked since.
    let loadedInferenceProvider: unknown = undefined;
    let loadedSecondaryModelId: string | null = null;
    let loadedSetupSettings: SettingsPayload | null = null;
    let settingsFormLoads = 0;

    /** One classifier read, bounded body included (see `fetchClassifierStatus`); false when it failed. */
    function loadClassifierStatus(signal?: AbortSignal): Guarded<boolean> {
        const request = ++classifierStatusRequest;
        const formLoad = settingsFormLoads;
        if (formLoad > 0 && !saving && settingsStore.settings) {
            adoptSavedSecondaryModel(
                settingsStore.settings.secondary_model_id,
                settingsStore.settings.active_model_id ?? classifierStatus?.effective_model_id ?? classifierStatus?.active_model_id ?? null
            );
        }
        classifierStatusReads += 1;
        return mapGuarded(
            fetchClassifierStatus(signal),
            (status) => {
                classifierStatusReads -= 1;
                if (request === classifierStatusRequest) {
                    classifierStatus = status;
                    reportRuntimeProblem();
                    // A status read that started before the form was last loaded, or
                    // that lands mid-save, may report a preference older than the form's.
                    if (formLoad === settingsFormLoads && !saving) {
                        adoptSavedInferenceProvider(status.selected_provider);
                        if (formLoad > 0 && settingsStore.settings) {
                            adoptSavedSecondaryModel(
                                settingsStore.settings.secondary_model_id,
                                status.effective_model_id ?? status.active_model_id ?? settingsStore.settings.active_model_id ?? null
                            );
                        }
                    }
                }
                return true;
            },
            (e) => {
                classifierStatusReads -= 1;
                console.error('Failed to load classifier status', e);
                return false;
            }
        );
    }

    // Activating a model saves that model's provider on the server. Without this,
    // the form and its saved baseline keep the old provider, and the next save of
    // an unrelated edit writes it back over the new one.
    function adoptSavedInferenceProvider(reportedProvider: unknown): void {
        const update = reconcileSavedInferenceProvider(reportedProvider, loadedInferenceProvider, inferenceProvider);
        if (!update) return;
        loadedInferenceProvider = update.saved;
        adoptSaved({ inference_provider: update.saved }, () => (inferenceProvider = update.form));
    }

    // Activating the configured second-opinion model clears secondary_model_id on the
    // server. Adopt that cleared value unless the owner staged a different valid model
    // here, so the form stays clean and an unrelated save cannot trip a 422.
    function adoptSavedSecondaryModel(
        reportedSecondary: string | null | undefined,
        activeModelId: string | null | undefined
    ): void {
        const update = reconcileSavedSecondaryModel(
            reportedSecondary,
            loadedSecondaryModelId,
            secondaryModelId,
            activeModelId
        );
        if (!update) return;
        loadedSecondaryModelId = update.saved;
        adoptSaved({ secondary_model_id: update.saved }, () => (secondaryModelId = update.form));
    }

    // A re-run overlays this form. Adopt confirmed wizard writes only for fields
    // the owner has not edited here, so an unrelated later save cannot undo setup.
    function reconcileLocalSettingsUpdate(patch: SettingsUpdate): void {
        if (saving || !loadedSetupSettings) return;
        const baseline = loadedSetupSettings;
        const confirmed: Partial<SettingsPayload> = {};
        function adopt<K extends keyof SettingsPayload>(key: K, current: SettingsPayload[K], previous: SettingsPayload[K], write: (value: SettingsPayload[K]) => void) {
            const saved = patch[key as keyof SettingsUpdate];
            if (saved === undefined || saved === null) return;
            const value = saved as SettingsPayload[K];
            if (JSON.stringify(current) === JSON.stringify(previous)) write(value);
            confirmed[key] = value;
        }
        adoptSaved(confirmed, () => {
            adopt('frigate_url', frigateUrl, baseline.frigate_url, value => frigateUrl = value);
            adopt('frigate_external_url', frigateExternalUrl, baseline.frigate_external_url || '', value => frigateExternalUrl = value || '');
            adopt('mqtt_server', mqttServer, baseline.mqtt_server, value => mqttServer = value);
            adopt('mqtt_port', mqttPort, baseline.mqtt_port, value => mqttPort = value);
            adopt('mqtt_auth', mqttAuth, baseline.mqtt_auth, value => mqttAuth = value);
            adopt('mqtt_username', mqttUsername, baseline.mqtt_username || '', value => mqttUsername = value || '');
            adopt('cameras', selectedCameras, baseline.cameras || [], value => selectedCameras = value);
            adopt('camera_roles', cameraRoles, baseline.camera_roles || {}, value => cameraRoles = { ...value });
            adopt('media_cache_high_quality_event_snapshots', cacheHighQualityEventSnapshots, baseline.media_cache_high_quality_event_snapshots ?? false, value => cacheHighQualityEventSnapshots = value);
            adopt('media_cache_max_size_mb', cacheMaxSizeMb, baseline.media_cache_max_size_mb ?? 0, value => cacheMaxSizeMb = value);
            adopt('birdnet_enabled', birdnetEnabled, baseline.birdnet_enabled ?? true, value => birdnetEnabled = value);
            adopt('birdnet_url', birdnetUrl, baseline.birdnet_url || '', value => birdnetUrl = value);
            adopt('ha_weather_enabled', haWeatherEnabled, baseline.ha_weather_enabled ?? false, value => haWeatherEnabled = value ?? false);
            adopt('ebird_enabled', ebirdEnabled, baseline.ebird_enabled ?? false, value => ebirdEnabled = value ?? false);
            adopt('ebird_locale', ebirdLocale, baseline.ebird_locale ?? 'en', value => ebirdLocale = value ?? 'en');
            adopt('inaturalist_enabled', inaturalistEnabled, baseline.inaturalist_enabled ?? false, value => inaturalistEnabled = value ?? false);
            adopt('birdweather_enabled', birdweatherEnabled, baseline.birdweather_enabled ?? false, value => birdweatherEnabled = value);
            adopt('llm_enabled', aiDraft.llmEnabled, baseline.llm_enabled ?? false, value => aiDraft = { ...aiDraft, llmEnabled: value });
            adopt('telemetry_enabled', telemetryEnabled, baseline.telemetry_enabled ?? true, value => telemetryEnabled = value);
            adopt('telemetry_health_enabled', telemetryHealthEnabled, baseline.telemetry_health_enabled ?? false, value => telemetryHealthEnabled = value ?? false);
            adopt('notification_language', notificationLanguage, baseline.notification_language ?? 'en', value => notificationLanguage = value);
            adopt('location_automatic', locationAuto, baseline.location_automatic ?? true, value => locationAuto = value ?? true);
            if (patch.location_state !== undefined) {
                if (locationState === (baseline.location_state || '')) {
                    locationState = patch.location_state || '';
                }
                confirmed.location_state = patch.location_state;
            }
            if (patch.location_country !== undefined) {
                if (locationCountry === (baseline.location_country || '')) {
                    locationCountry = patch.location_country || '';
                }
                confirmed.location_country = patch.location_country;
            }
            adopt('location_weather_unit_system', locationWeatherUnitSystem, baseline.location_weather_unit_system ?? 'metric', value => locationWeatherUnitSystem = (value === 'imperial' || value === 'british' ? value : 'metric'));
            // Coordinates form one input: never combine half an unsaved pair with setup.
            if (patch.location_latitude !== undefined && patch.location_longitude !== undefined) {
                if (locationLat === (baseline.location_latitude ?? null) && locationLon === (baseline.location_longitude ?? null)) {
                    locationLat = patch.location_latitude;
                    locationLon = patch.location_longitude;
                }
                confirmed.location_latitude = patch.location_latitude;
                confirmed.location_longitude = patch.location_longitude;
            }
            if (patch.inference_provider !== undefined) adoptSavedInferenceProvider(patch.inference_provider);
            if (patch.mqtt_password && patch.mqtt_password !== '***REDACTED***') {
                mqttPasswordSaved = !mqttPassword;
                confirmed.mqtt_password = '***REDACTED***';
            }
        });
        loadedSetupSettings = { ...baseline, ...confirmed };
    }

    /** BirdNET-Go sources heard recently, offered on Integrations when mapping a camera's audio. */
    // A save reads these again; the read it supersedes is cancelled, and its answer, if it still
    // arrives, describes the old connection and is dropped.
    const birdnetSourceReads = createSupersedingRead();
    const recordingClipReads = createSupersedingRead();

    async function loadBirdnetSources(signal?: AbortSignal): Promise<void> {
        const read = birdnetSourceReads.begin(signal);
        loadingBirdnetSources = true;
        birdnetSourcesError = null;
        try {
            const sources = await fetchAudioSources(100, read.signal);
            if (read.isCurrent()) birdnetSourceOptions = sources;
        } catch (e) {
            // Cancelled because the tab closed or a newer read began: nothing failed, and nothing is shown.
            if (read.signal.aborted || !read.isCurrent()) return;
            birdnetSourceOptions = [];
            birdnetSourcesError = e instanceof Error ? e.message : 'Failed to load BirdNET sources';
            console.error('Failed to load BirdNET source helper data', e);
        } finally {
            if (read.isCurrent()) loadingBirdnetSources = false;
        }
    }

    async function loadRecordingClipCapability(signal?: AbortSignal): Promise<void> {
        const read = recordingClipReads.begin(signal);
        recordingClipCapabilityLoading = true;
        try {
            const capability = await fetchRecordingClipCapability(read.signal);
            if (read.isCurrent()) recordingClipCapability = capability;
        } catch (e) {
            if (read.signal.aborted || !read.isCurrent()) return;
            console.error('Failed to load recording clip capability', e);
            recordingClipCapability = null;
        } finally {
            if (read.isCurrent()) recordingClipCapabilityLoading = false;
        }
    }

    // Puts every saved value into the form. Loading uses it after a read; Discard uses it with the
    // copy already held, so throwing changes away needs no request and cannot fail.
    function applySavedSettings(settings: SettingsPayload): void {
        frigateUrl = settings.frigate_url;
        frigateIngestLabels = (settings.frigate_ingest_labels ?? ['bird']).join(', ');
        frigateExternalUrl = settings.frigate_external_url || '';
        mqttServer = settings.mqtt_server;
        mqttPort = settings.mqtt_port;
        mqttAuth = settings.mqtt_auth;
        mqttUsername = settings.mqtt_username || '';
        if (settings.mqtt_password === '***REDACTED***') {
            mqttPasswordSaved = true;
            mqttPassword = '';
        } else {
            mqttPasswordSaved = false;
            mqttPassword = settings.mqtt_password || '';
        }
        birdnetEnabled = settings.birdnet_enabled ?? true;
        birdnetUrl = settings.birdnet_url || '';
        birdnetExternalUrl = settings.birdnet_external_url || '';
        audioTopic = settings.audio_topic || 'birdnet/text';
        refillTopic = settings.refill_topic ?? '';
        cameraAudioMapping = settings.camera_audio_mapping || {};
        if (typeof cameraAudioMapping !== 'object' || Array.isArray(cameraAudioMapping)) {
            cameraAudioMapping = {};
        }
        cameraRoles = settings.camera_roles || {};
        if (typeof cameraRoles !== 'object' || Array.isArray(cameraRoles)) {
            cameraRoles = {};
        }
        gardenCameras = settings.garden_cameras || [];
        gardenMotionCameras = settings.garden_motion_cameras || [];
        gardenLabels = (settings.garden_labels || ['cat', 'dog']).join(', ');
        gardenMotionConfidence = settings.garden_motion_confidence ?? 0.5;
        gardenNotificationsEnabled = settings.garden_notifications_enabled ?? false;
        gardenNotificationChannels = settings.garden_notification_channels ?? [];
        gardenNotificationsUseBirdChannels = settings.garden_notifications_use_bird_channels ?? true;
        gardenNotificationsIncludePhoto = settings.garden_notifications_include_photo ?? true;
        gardenAutomaticNaming = settings.garden_automatic_naming ?? true;
        gardenNamingThreshold = settings.garden_naming_threshold ?? 0.8;
        gardenDomesticBirds = [...(settings.garden_domestic_birds ?? [])];
        nestDedupeMinutes = typeof settings.nest_dedupe_minutes === 'number' && settings.nest_dedupe_minutes > 0
            ? settings.nest_dedupe_minutes
            : 30;
        audioBufferHours = settings.audio_buffer_hours ?? 24;
        audioCorrelationWindowSeconds = settings.audio_correlation_window_seconds ?? 300;
        classificationImageSource = settings.classification_image_source ?? 'frigate_snapshot';
        recordingFrameDelaySeconds = settings.recording_frame_delay_seconds ?? 12;
        clipsEnabled = settings.clips_enabled ?? true;
        recordingClipEnabled = settings.recording_clip_enabled ?? false;
        recordingClipBeforeSeconds = settings.recording_clip_before_seconds ?? 30;
        recordingClipAfterSeconds = settings.recording_clip_after_seconds ?? 90;
        threshold = settings.classification_threshold;
        minConfidence = settings.classification_min_confidence ?? 0.4;
        liveWorkerCount = settings.live_worker_count ?? null;
        backgroundWorkerCount = settings.background_worker_count ?? null;
        trustFrigateSublabel = settings.trust_frigate_sublabel ?? true;
        writeFrigateSublabel = settings.write_frigate_sublabel ?? true;
        notifyOnHeldSpecies = settings.notify_on_held_species ?? false;
        const { fontTheme, colorTheme, ...savedAppearanceChoices } = appearanceSection.decode(settings);
        appearanceChoices = savedAppearanceChoices;
        themeStore.setFontTheme(fontTheme);
        themeStore.setColorTheme(colorTheme);
        personalizedRerankEnabled = settings.personalized_rerank_enabled ?? false;
        visitGapSeconds = settings.visit_gap_seconds ?? 60;
        rangeFilterEnabled = settings.range_filter_enabled ?? false;
        rangeFilterRegionLevel = settings.range_filter_region_level ?? 'county';
        autoVideoClassification = settings.auto_video_classification ?? false;
        videoClassificationDelay = settings.video_classification_delay ?? 30;
        videoClassificationMaxRetries = settings.video_classification_max_retries ?? 3;
        videoClassificationFrames = settings.video_classification_frames ?? 15;
        birdModelRegionOverride = resolveBirdModelRegionOverrideFromSettings(settings.bird_model_region_override);
        secondaryModelId = settings.secondary_model_id ?? null;
        secondaryModelIdleUnloadSeconds = settings.secondary_model_idle_unload_seconds ?? 90;
        birdFinder = parseBirdFinder(settings.bird_crop_accurate_detector);
        birdFinderProvider = settings.bird_crop_inference_provider ?? 'auto';
        imageExecutionMode = settings.image_execution_mode ?? 'subprocess';
        strictNonFiniteOutput = settings.strict_non_finite_output ?? true;
        betaGardenAnimals = settings.beta_garden_animals ?? false;
        inferenceProvider = parseInferenceProvider(settings.inference_provider) ?? 'auto';
        videoCircuitOpen = settings.video_classification_circuit_open ?? false;
        videoCircuitUntil = settings.video_classification_circuit_until ?? null;
        videoCircuitFailures = settings.video_classification_circuit_failures ?? 0;
        selectedCameras = settings.cameras || [];
        retentionDays = settings.retention_days || 0;
        maintenanceMaxConcurrent = settings.maintenance_max_concurrent ?? 1;
        frigateMissingBehavior = normalizeFrigateMissingBehavior(settings.frigate_missing_behavior);
        {
            const autoMediaIntegrityScan = (settings.auto_purge_missing_clips ?? false) || (settings.auto_purge_missing_snapshots ?? false);
            autoPurgeMissingClips = autoMediaIntegrityScan;
            autoPurgeMissingSnapshots = autoMediaIntegrityScan;
        }
        autoAnalyzeUnknowns = settings.auto_analyze_unknowns ?? false;
        autoAnalyzeUnknownsTime = settings.auto_analyze_unknowns_time ?? DEFAULT_ANALYSIS_TIME;
        // Media cache settings
        cacheClips = settings.media_cache_clips ?? false;
        cacheHighQualityEventSnapshots = settings.media_cache_high_quality_event_snapshots ?? false;
        cacheHighQualityEventSnapshotJpegQuality = settings.media_cache_high_quality_event_snapshot_jpeg_quality ?? 90;
        cacheRetentionDays = settings.media_cache_retention_days ?? 0;
        cachePerSpeciesMaximum = settings.media_cache_per_species_maximum ?? 0;
        cacheMaxSizeMb = settings.media_cache_max_size_mb ?? 0;
        cacheMaxSizeInvalid = false;
        cacheAutomaticMultiBirdScan = settings.media_cache_automatic_multi_bird_scan ?? false;
        cacheBirdScanMode = settings.media_cache_bird_scan_mode ?? 'intensive';
        cachePerSpeciesMinimum = settings.media_cache_per_species_minimum ?? 0;
        // Location settings
        locationLat = settings.location_latitude ?? null;
        locationLon = settings.location_longitude ?? null;
        locationState = settings.location_state ?? '';
        locationCountry = settings.location_country ?? '';
        locationAuto = settings.location_automatic ?? true;
        locationWeatherUnitSystem = ((settings.location_weather_unit_system as 'metric' | 'imperial' | 'british') ?? (settings.location_temperature_unit === 'fahrenheit' ? 'imperial' : 'metric'));
        // BirdWeather settings
        birdweatherEnabled = settings.birdweather_enabled ?? false;
        if (settings.birdweather_station_token === '***REDACTED***') {
            birdweatherStationTokenSaved = true;
            birdweatherStationToken = '';
        } else {
            birdweatherStationTokenSaved = false;
            birdweatherStationToken = settings.birdweather_station_token ?? '';
        }
        haWeatherEnabled = settings.ha_weather_enabled ?? false;
        haWeatherBaseUrl = settings.ha_weather_base_url ?? '';
        if (settings.ha_weather_access_token === '***REDACTED***') {
            haWeatherAccessTokenSaved = true;
            haWeatherAccessToken = '';
        } else {
            haWeatherAccessTokenSaved = false;
            haWeatherAccessToken = settings.ha_weather_access_token ?? '';
        }
        haWeatherEntity = settings.ha_weather_entity ?? '';
        haWeatherTemperatureEntity = settings.ha_weather_temperature_entity ?? '';
        haWeatherWindSpeedEntity = settings.ha_weather_wind_speed_entity ?? '';
        haWeatherWindDirectionEntity = settings.ha_weather_wind_direction_entity ?? '';
        haWeatherCloudCoverEntity = settings.ha_weather_cloud_cover_entity ?? '';
        haWeatherPrecipitationEntity = settings.ha_weather_precipitation_entity ?? '';
        haWeatherRainEntity = settings.ha_weather_rain_entity ?? '';
        haWeatherSnowfallEntity = settings.ha_weather_snowfall_entity ?? '';
        haWeatherIlluminanceEntity = settings.ha_weather_illuminance_entity ?? '';
        // eBird settings
        ebirdEnabled = settings.ebird_enabled ?? false;
        if (settings.ebird_api_key === '***REDACTED***') {
            ebirdApiKeySaved = true;
            ebirdApiKey = '';
        } else {
            ebirdApiKeySaved = false;
            ebirdApiKey = settings.ebird_api_key || '';
        }
        ebirdDefaultRadiusKm = settings.ebird_default_radius_km ?? 25;
        ebirdDefaultDaysBack = settings.ebird_default_days_back ?? 14;
        ebirdMaxResults = settings.ebird_max_results ?? 25;
        ebirdLocale = settings.ebird_locale ?? 'en';
        // iNaturalist settings
        inaturalistEnabled = settings.inaturalist_enabled ?? false;
        if (settings.inaturalist_client_id === '***REDACTED***') {
            inaturalistClientIdSaved = true;
            inaturalistClientId = '';
        } else {
            inaturalistClientIdSaved = false;
            inaturalistClientId = settings.inaturalist_client_id || '';
        }
        if (settings.inaturalist_client_secret === '***REDACTED***') {
            inaturalistClientSecretSaved = true;
            inaturalistClientSecret = '';
        } else {
            inaturalistClientSecretSaved = false;
            inaturalistClientSecret = settings.inaturalist_client_secret || '';
        }
        inaturalistDefaultLat = settings.inaturalist_default_latitude ?? null;
        inaturalistDefaultLon = settings.inaturalist_default_longitude ?? null;
        inaturalistDefaultPlace = settings.inaturalist_default_place_guess ?? '';
        inaturalistConnectedUser = settings.inaturalist_connected_user ?? null;
        // Enrichment settings
        enrichmentDraft = enrichmentSection.decode(settings);
        aiDraft = aiSection.decode(settings);
        // Telemetry
        telemetryEnabled = settings.telemetry_enabled ?? true;
        telemetryHealthEnabled = settings.telemetry_health_enabled ?? false;
        telemetryInstallationId = settings.telemetry_installation_id;
        telemetryPlatform = settings.telemetry_platform;
        telemetryPayloadPreview = settings.telemetry_payload_preview;
        // Authentication + Public access
        authEnabled = settings.auth_enabled ?? false;
        authUsername = settings.auth_username || 'admin';
        authHasPassword = settings.auth_has_password ?? false;
        authPassword = '';
        authPasswordConfirm = '';
        authRecoveryEmail = settings.auth_recovery_email ?? '';
        authSsoGoogleEnabled = authEnabled ? (settings.auth_sso_google_enabled ?? false) : false;
        authSsoGoogleClientId = settings.auth_sso_google_client_id ?? '';
        if (settings.auth_sso_google_client_secret === '***REDACTED***') {
            authSsoGoogleClientSecretSaved = true;
            authSsoGoogleClientSecret = '';
        } else {
            authSsoGoogleClientSecretSaved = false;
            authSsoGoogleClientSecret = settings.auth_sso_google_client_secret || '';
        }
        authSsoGoogleAllowedIdentities = Array.isArray(settings.auth_sso_google_allowed_identities)
            ? settings.auth_sso_google_allowed_identities.join(', ')
            : '';
        authSsoGithubEnabled = authEnabled ? (settings.auth_sso_github_enabled ?? false) : false;
        authSsoGithubClientId = settings.auth_sso_github_client_id ?? '';
        if (settings.auth_sso_github_client_secret === '***REDACTED***') {
            authSsoGithubClientSecretSaved = true;
            authSsoGithubClientSecret = '';
        } else {
            authSsoGithubClientSecretSaved = false;
            authSsoGithubClientSecret = settings.auth_sso_github_client_secret || '';
        }
        authSsoGithubAllowedIdentities = Array.isArray(settings.auth_sso_github_allowed_identities)
            ? settings.auth_sso_github_allowed_identities.join(', ')
            : '';
        authSsoOidcEnabled = authEnabled ? (settings.auth_sso_oidc_enabled ?? false) : false;
        authSsoOidcDisplayName = settings.auth_sso_oidc_display_name ?? 'OpenID Connect';
        authSsoOidcIssuerUrl = settings.auth_sso_oidc_issuer_url ?? '';
        authSsoOidcClientId = settings.auth_sso_oidc_client_id ?? '';
        if (settings.auth_sso_oidc_client_secret === '***REDACTED***') {
            authSsoOidcClientSecretSaved = true;
            authSsoOidcClientSecret = '';
        } else {
            authSsoOidcClientSecretSaved = false;
            authSsoOidcClientSecret = settings.auth_sso_oidc_client_secret || '';
        }
        authSsoOidcClearClientSecret = Boolean(
            (settings as SettingsPayload & { auth_sso_oidc_clear_client_secret?: boolean })
                .auth_sso_oidc_clear_client_secret
        );
        authSsoOidcScopes = settings.auth_sso_oidc_scopes ?? 'openid email profile';
        authSsoOidcGroupClaim = settings.auth_sso_oidc_group_claim ?? 'groups';
        authSsoOidcAllowedIdentities = Array.isArray(settings.auth_sso_oidc_allowed_identities)
            ? settings.auth_sso_oidc_allowed_identities.join(', ')
            : '';
        authSessionExpiryHours = settings.auth_session_expiry_hours ?? 168;
        const proxyHosts = savedTrustedProxyHosts(settings.trusted_proxy_hosts);
        const proxyHostsDefault = proxyHosts.length === 1 && proxyHosts[0] === '*';
        trustedProxyHostsSuggested = proxyHostsDefault;
        trustedProxyHosts = proxyHostsDefault ? ['nginx-rp', 'cloudflare-tunnel'] : proxyHosts;
        publicAccessEnabled = settings.public_access_enabled ?? false;
        publicAccessShowCameraNames = settings.public_access_show_camera_names ?? true;
        publicAccessShowAiConversation = settings.public_access_show_ai_conversation ?? false;
        publicAccessAllowClipDownloads = settings.public_access_allow_clip_downloads ?? false;
        publicAccessShowAudio = settings.public_access_show_audio ?? true;
        publicAccessShowSnapshots = settings.public_access_show_snapshots ?? true;
        publicAccessShowClips = settings.public_access_show_clips ?? true;
        publicAccessLocationPrecision = (settings.public_access_location_precision as 'approximate' | 'exact') ?? 'approximate';
        publicAccessHistoricalDaysMode = normalizePublicDaysMode(settings.public_access_historical_days_mode);
        publicAccessHistoricalDays = settings.public_access_historical_days ?? 7;
        publicAccessMediaDaysMode = normalizePublicDaysMode(settings.public_access_media_days_mode);
        publicAccessMediaHistoricalDays = settings.public_access_media_historical_days ?? 7;
        publicAccessRateLimitPerMinute = settings.public_access_rate_limit_per_minute ?? 30;
        publicAccessExternalBaseUrl = settings.public_access_external_base_url ?? '';
        debugUiEnabled = settings.debug_ui_enabled ?? false;

        // Notifications
        discordEnabled = settings.notifications_discord_enabled ?? false;
        if (settings.notifications_discord_webhook_url === '***REDACTED***') {
            discordWebhookSaved = true;
            discordWebhook = '';
        } else {
            discordWebhookSaved = false;
            discordWebhook = settings.notifications_discord_webhook_url || '';
        }
        discordUsername = settings.notifications_discord_username || 'YA-WAMF';

        pushoverEnabled = settings.notifications_pushover_enabled ?? false;
        if (settings.notifications_pushover_user_key === '***REDACTED***') {
            pushoverUserSaved = true;
            pushoverUser = '';
        } else {
            pushoverUserSaved = false;
            pushoverUser = settings.notifications_pushover_user_key || '';
        }
        if (settings.notifications_pushover_api_token === '***REDACTED***') {
            pushoverTokenSaved = true;
            pushoverToken = '';
        } else {
            pushoverTokenSaved = false;
            pushoverToken = settings.notifications_pushover_api_token || '';
        }
        pushoverPriority = settings.notifications_pushover_priority ?? 0;
        pushoverDevice = settings.notifications_pushover_device ?? '';
        discordIncludeSnapshot = settings.notifications_discord_include_snapshot ?? true;
        pushoverIncludeSnapshot = settings.notifications_pushover_include_snapshot ?? true;
        telegramIncludeSnapshot = settings.notifications_telegram_include_snapshot ?? true;

        telegramEnabled = settings.notifications_telegram_enabled ?? false;
        if (settings.notifications_telegram_bot_token === '***REDACTED***') {
            telegramTokenSaved = true;
            telegramToken = '';
        } else {
            telegramTokenSaved = false;
            telegramToken = settings.notifications_telegram_bot_token || '';
        }
        if (settings.notifications_telegram_chat_id === '***REDACTED***') {
            telegramChatIdSaved = true;
            telegramChatId = '';
        } else {
            telegramChatIdSaved = false;
            telegramChatId = settings.notifications_telegram_chat_id || '';
        }

        emailEnabled = settings.notifications_email_enabled ?? false;
        emailUseOAuth = settings.notifications_email_use_oauth ?? false;
        emailOAuthProvider = settings.notifications_email_oauth_provider || null;
        emailConnectedEmail = settings.notifications_email_connected_email || null;
        emailOnlyOnEnd = settings.notifications_email_only_on_end ?? false;
        emailGmailClientId = settings.notifications_email_gmail_client_id || '';
        if (settings.notifications_email_gmail_client_secret === '***REDACTED***') {
            emailGmailClientSecretSaved = true;
            emailGmailClientSecret = '';
        } else {
            emailGmailClientSecretSaved = false;
            emailGmailClientSecret = settings.notifications_email_gmail_client_secret || '';
        }
        emailOutlookClientId = settings.notifications_email_outlook_client_id || '';
        if (settings.notifications_email_outlook_client_secret === '***REDACTED***') {
            emailOutlookClientSecretSaved = true;
            emailOutlookClientSecret = '';
        } else {
            emailOutlookClientSecretSaved = false;
            emailOutlookClientSecret = settings.notifications_email_outlook_client_secret || '';
        }
        notificationLanguage = settings.notification_language ?? 'en';
        emailSmtpHost = settings.notifications_email_smtp_host || '';
        emailSmtpPort = settings.notifications_email_smtp_port ?? 587;
        emailSmtpUsername = settings.notifications_email_smtp_username || '';
        if (settings.notifications_email_smtp_password === '***REDACTED***') {
            emailSmtpPasswordSaved = true;
            emailSmtpPassword = '';
        } else {
            emailSmtpPasswordSaved = false;
            emailSmtpPassword = settings.notifications_email_smtp_password || '';
        }
        emailSmtpUseTls = settings.notifications_email_smtp_use_tls ?? true;
        emailFromEmail = settings.notifications_email_from_email || '';
        emailToEmail = settings.notifications_email_to_email || '';
        emailIncludeSnapshot = settings.notifications_email_include_snapshot ?? true;
        emailDashboardUrl = settings.notifications_email_dashboard_url || '';
        instanceUrl = settings.notifications_instance_url || '';
        notifyLinkTarget = settings.notifications_link_target ?? 'yawamf';

        filterSpeciesMode = inferNotificationSpeciesMode(settings);
        filterSpeciesEntries = mergeBlockedSpeciesEntries(notificationSpeciesEntriesForMode(settings, filterSpeciesMode));
        filterWhitelist = filterSpeciesMode === 'whitelist' ? (settings.notifications_filter_species_whitelist || []) : [];
        filterConfidence = settings.notifications_filter_min_confidence ?? 0.7;
        filterAudioOnly = settings.notifications_filter_audio_confirmed_only ?? false;
        notifyMode = savedNotifyMode(settings);
        notifyOnInsert = settings.notifications_notify_on_insert ?? true;
        notifyOnUpdate = settings.notifications_notify_on_update ?? false;
        notifyDelayUntilVideo = settings.notifications_delay_until_video ?? false;
        notifyVideoFallbackTimeout = settings.notifications_video_fallback_timeout ?? 45;
        notifyCooldownMinutes = settings.notifications_notification_cooldown_minutes ?? 0;
        cameraOfflineEnabled = settings.notifications_camera_offline_enabled ?? false;
        cameraOfflineGraceSeconds = settings.notifications_camera_offline_grace_seconds ?? 120;
        cameraOfflineNotifyRecovery = settings.notifications_camera_offline_notify_recovery ?? true;

        accessibilityDraft = accessibilitySection.decode(settings);
        blockedLabels = [...blockedLabelsBaseline];
        blockedSpecies = [...blockedSpeciesBaseline];
        heldSpecies = [...heldSpeciesBaseline];
    }

    // What the blocked-list editor shows for saved settings: an older free-text label that names one
    // species is offered as that species.
    async function readBlockedLists(settings: SettingsPayload): Promise<BlockedListsRead> {
        const loaded = {
            labels: [...(settings.blocked_labels || [])],
            species: [...((settings.blocked_species || []) as BlockedSpeciesEntry[])],
            held: [...(settings.held_species ?? [])]
        };
        return blockedListsRead(loaded, await migrateLegacyBlockedLabels(loaded.labels, (query) => searchSpecies(query, 50, true)));
    }

    function showBlockedLists(read: BlockedListsRead): void {
        blockedLabels = [...read.form.labels];
        blockedSpecies = [...read.form.species];
        heldSpecies = [...read.form.held];
        blockedLabelsBaseline = [...read.form.labels];
        blockedSpeciesBaseline = [...read.form.species];
        heldSpeciesBaseline = [...read.form.held];
        blockedListsLastRead = read;
    }

    const blockedListsEditedHere = (): boolean => blockedListsEdited(
        { labels: blockedLabels, species: blockedSpecies, held: heldSpecies },
        { labels: blockedLabelsBaseline, species: blockedSpeciesBaseline, held: heldSpeciesBaseline }
    );

    // Every read of the blocked lists, filling the form or following a notice, takes the next number;
    // only the newest one started may show its lists, so a slow older read never replaces a newer one.
    let blockedListsReads = 0;
    // Form reads in flight. A notice that arrives during one, during a save, or while the lists hold
    // unsaved edits waits until all of those have ended.
    let formReadsInFlight = 0;
    let blockedListsNoticeWaiting = false;

    const blockedListsBusy = (): boolean => saving || formReadsInFlight > 0 || settingsFormLoads === 0;

    // Block this species, its Undo, or a save in another tab can change the blocked lists while this
    // form is open. Unedited lists follow the saved ones; edited lists are kept, and saving them
    // applies only this form's additions and removals.
    function noticeBlockedListsChanged(): void {
        if (blockedListsBusy()) {
            blockedListsNoticeWaiting = true;
            return;
        }
        void followBlockedListsSavedElsewhere();
    }

    function followWaitingBlockedListsNotice(): void {
        if (!blockedListsNoticeWaiting || blockedListsBusy()) return;
        blockedListsNoticeWaiting = false;
        void followBlockedListsSavedElsewhere();
    }

    async function followBlockedListsSavedElsewhere(): Promise<void> {
        const read = ++blockedListsReads;
        if (blockedListsEditedHere()) {
            blockedListsNoticeWaiting = true;
            return;
        }
        let next: BlockedListsRead;
        let saved: SettingsPayload;
        try {
            saved = await fetchSettings();
            next = await readBlockedLists(saved);
        } catch {
            // A save still sends only this form's edits; the next notice or reload reads them again.
            return;
        }
        if (read !== blockedListsReads) return;
        if (blockedListsEditedHere()) {
            blockedListsNoticeWaiting = true;
            return;
        }
        settingsStore.patch({ blocked_labels: saved.blocked_labels, blocked_species: saved.blocked_species, held_species: saved.held_species });
        showBlockedLists(next);
    }

    let secondaryModelReads = 0;

    async function reconcileExternalSecondaryModelChange(): Promise<void> {
        if (saving || settingsFormLoads === 0 || formReadsInFlight > 0) return;
        const read = ++secondaryModelReads;
        const formLoad = settingsFormLoads;
        let saved: SettingsPayload;
        try {
            saved = await fetchSettings();
        } catch {
            return;
        }
        if (read !== secondaryModelReads || formLoad !== settingsFormLoads || saving || formReadsInFlight > 0) return;
        adoptSavedSecondaryModel(
            saved.secondary_model_id,
            saved.active_model_id ?? classifierStatus?.effective_model_id ?? classifierStatus?.active_model_id ?? null
        );
    }

    onMount(() => subscribeSettingsChanged((changedFields) => {
        if (blockedListsMayHaveChanged(changedFields)) noticeBlockedListsChanged();
        if (
            changedFields === null
            || changedFields.includes('secondary_model_id')
            || changedFields.includes('classification')
        ) {
            void reconcileExternalSecondaryModelChange();
        }
    }));

    // A notice kept while the lists held edits is followed once they no longer do: after Discard
    // changes, or once the owner puts the lists back as they were. Following it reads the server.
    $effect(() => {
        if (blockedListsEditedHere()) return;
        untrack(followWaitingBlockedListsNotice);
    });

    // `keepEditsSince` keeps what was typed after that moment; without it the saved copy replaces the form.
    async function loadSettings(silent = false, shareShellRead = false, rethrowAuthError = false, keepEditsSince: FormMoment | null = null) {
        if (!silent) loading = true;
        const blockedListsTurn = ++blockedListsReads;
        formReadsInFlight += 1;
        try {
            const settings = shareShellRead ? await settingsStore.read(SHARED_SETTINGS_READ_MS) : await fetchSettings();
            loadedSetupSettings = settings;
            // A shared read is the store's own copy; handing it back would restart its age.
            // The older labels are looked up first, so nothing typed meanwhile falls between the two.
            const readFirst = keepEditsSince ? await readBlockedLists(settings) : null;
            if (!shareShellRead) settingsStore.update(settings);
            if (keepEditsSince) {
                refillKeepingEdits(settings, blockedListsTurn === blockedListsReads ? readFirst : null, keepEditsSince);
            } else {
                applySavedSettings(settings);
                formAsFilled = buildSettingsPayload();
            }
            reportRuntimeProblem();
            loadedInferenceProvider = settings.inference_provider;
            loadedSecondaryModelId = settings.secondary_model_id ?? null;
            settingsFormLoads += 1;
            accessibilityFormFilled = true;
            if (!keepEditsSince) {
                const read = await readBlockedLists(settings);
                if (blockedListsTurn === blockedListsReads) showBlockedLists(read);
            }
            settingsLoadFailed = false;
        } catch (e) {
            if (rethrowAuthError && e instanceof ApiRequestError && e.status === 401) {
                throw e;
            }
            // A page-opening read that failed leaves nothing trustworthy to edit; the page says so
            // and offers the read again. A refresh behind a form already shown only reports itself.
            if (silent) notify('error', $_('notifications.settings_load_failed'));
            else settingsLoadFailed = true;
        } finally {
            if (!silent) loading = false;
            formReadsInFlight -= 1;
            followWaitingBlockedListsNotice();
        }
    }

    async function loadCameras() {
        camerasLoading = true;
        try {
            const config = await fetchFrigateConfig();
            if (config && typeof config === 'object' && 'cameras' in config) {
                const cameras = config.cameras;
                if (cameras && typeof cameras === 'object') {
                    availableCameras = Object.keys(cameras);
                    frigateCameras = Object.keys(cameras);
                    frigateCamerasFailed = false;
                    return;
                }
            }
            frigateCamerasFailed = frigateCameras === null;
        } catch (e) {
            console.error('Failed to load cameras from Frigate', e);
            frigateCamerasFailed = frigateCameras === null;
            if (selectedCameras.length > 0 && availableCameras.length === 0) {
                 availableCameras = [...selectedCameras];
            }
        } finally {
            camerasLoading = false;
        }
    }

    // Every field the form edits, in the server's names. A save sends only the edited ones.
    function buildSettingsPayload(): SettingsUpdate {
        return {
            frigate_url: frigateUrl,
            frigate_ingest_labels: frigateIngestLabels.split(',').map((l) => l.trim()).filter(Boolean),
            frigate_external_url: frigateExternalUrl,
            mqtt_server: mqttServer,
            mqtt_port: mqttPort,
            mqtt_auth: mqttAuth,
            mqtt_username: mqttUsername,
            mqtt_password: mqttPassword,
            birdnet_enabled: birdnetEnabled,
            birdnet_url: birdnetUrl,
            birdnet_external_url: birdnetExternalUrl,
            audio_topic: audioTopic,
            refill_topic: refillTopic.trim(),
            camera_audio_mapping: cameraAudioMapping,
            camera_roles: cameraRoles,
            garden_cameras: gardenCameras,
            garden_motion_cameras: gardenMotionCameras,
            garden_labels: gardenLabels.split(/[,;\n]+/).map(label => label.trim().toLowerCase()).filter(Boolean),
            garden_motion_confidence: gardenMotionConfidence,
            garden_notifications_enabled: gardenNotificationsEnabled,
            garden_notification_channels: gardenNotificationChannels,
            garden_notifications_use_bird_channels: gardenNotificationsUseBirdChannels,
            garden_notifications_include_photo: gardenNotificationsIncludePhoto,
            garden_automatic_naming: gardenAutomaticNaming,
            garden_naming_threshold: gardenNamingThreshold,
            garden_domestic_birds: gardenDomesticBirds,
            nest_dedupe_minutes: nestDedupeMinutes,
            audio_buffer_hours: audioBufferHours,
            audio_correlation_window_seconds: audioCorrelationWindowSeconds,
            classification_image_source: classificationImageSource,
            recording_frame_delay_seconds: recordingFrameDelaySeconds,
            clips_enabled: clipsEnabled,
            recording_clip_enabled: recordingClipEnabled,
            recording_clip_before_seconds: recordingClipBeforeSeconds,
            recording_clip_after_seconds: recordingClipAfterSeconds,
            classification_threshold: threshold,
            classification_min_confidence: minConfidence,
            live_worker_count: liveWorkerCount,
            background_worker_count: backgroundWorkerCount,
            trust_frigate_sublabel: trustFrigateSublabel,
            write_frigate_sublabel: writeFrigateSublabel,
            personalized_rerank_enabled: personalizedRerankEnabled,
            visit_gap_seconds: visitGapSeconds,
            range_filter_enabled: rangeFilterEnabled,
            range_filter_region_level: rangeFilterRegionLevel,
            auto_video_classification: autoVideoClassification,
            video_classification_delay: videoClassificationDelay,
            video_classification_max_retries: videoClassificationMaxRetries,
            video_classification_frames: videoClassificationFrames,
            ...buildBirdModelRegionOverrideSettings(birdModelRegionOverride),
            secondary_model_id: secondaryModelId ?? null,
            secondary_model_idle_unload_seconds: secondaryModelIdleUnloadSeconds,
            bird_crop_accurate_detector: birdFinder,
            bird_crop_inference_provider: birdFinderProvider,
            image_execution_mode: imageExecutionMode,
            strict_non_finite_output: strictNonFiniteOutput,
            beta_garden_animals: betaGardenAnimals,
            inference_provider: inferenceProviderForSave(inferenceProvider, settingsStore.settings?.inference_provider),
            cameras: selectedCameras,
            retention_days: retentionDays,
            maintenance_max_concurrent: maintenanceMaxConcurrent,
            frigate_missing_behavior: frigateMissingBehavior,
            auto_purge_missing_clips: autoPurgeMissingClips,
            auto_purge_missing_snapshots: autoPurgeMissingSnapshots,
            auto_analyze_unknowns: autoAnalyzeUnknowns,
            auto_analyze_unknowns_time: autoAnalyzeUnknownsTime,
            blocked_labels: blockedLabels,
            blocked_species: blockedSpecies,
            held_species: heldSpecies,
            notify_on_held_species: notifyOnHeldSpecies,
            media_cache_clips: cacheClips,
            media_cache_high_quality_event_snapshots: cacheHighQualityEventSnapshots,
            // Compatibility field: best-available snapshots always attempt an automatic crop.
            media_cache_high_quality_event_snapshot_jpeg_quality: cacheHighQualityEventSnapshotJpegQuality,
            media_cache_retention_days: cacheRetentionDays,
            media_cache_per_species_maximum: cachePerSpeciesMaximum,
            media_cache_max_size_mb: cacheMaxSizeMb,
            media_cache_automatic_multi_bird_scan: cacheAutomaticMultiBirdScan,
            media_cache_bird_scan_mode: cacheBirdScanMode,
            media_cache_per_species_minimum: cachePerSpeciesMinimum,
            location_latitude: locationLat,
            location_longitude: locationLon,
            location_state: locationState || null,
            location_country: locationCountry || null,
            location_automatic: locationAuto,
            location_weather_unit_system: locationWeatherUnitSystem,
            birdweather_enabled: birdweatherEnabled,
            birdweather_station_token: birdweatherStationToken,
            ha_weather_enabled: haWeatherEnabled,
            ha_weather_base_url: haWeatherBaseUrl || null,
            ha_weather_access_token: haWeatherAccessToken,
            ha_weather_entity: haWeatherEntity || null,
            ha_weather_temperature_entity: haWeatherTemperatureEntity || null,
            ha_weather_wind_speed_entity: haWeatherWindSpeedEntity || null,
            ha_weather_wind_direction_entity: haWeatherWindDirectionEntity || null,
            ha_weather_cloud_cover_entity: haWeatherCloudCoverEntity || null,
            ha_weather_precipitation_entity: haWeatherPrecipitationEntity || null,
            ha_weather_rain_entity: haWeatherRainEntity || null,
            ha_weather_snowfall_entity: haWeatherSnowfallEntity || null,
            ha_weather_illuminance_entity: haWeatherIlluminanceEntity.trim() || null,
            ebird_enabled: ebirdEnabled,
            ebird_api_key: ebirdApiKey,
            ebird_default_radius_km: ebirdDefaultRadiusKm,
            ebird_default_days_back: ebirdDefaultDaysBack,
            ebird_max_results: ebirdMaxResults,
            ebird_locale: ebirdLocale,
            inaturalist_enabled: inaturalistEnabled,
            inaturalist_client_id: inaturalistClientId,
            inaturalist_client_secret: inaturalistClientSecret,
            inaturalist_default_latitude: inaturalistDefaultLat,
            inaturalist_default_longitude: inaturalistDefaultLon,
            inaturalist_default_place_guess: inaturalistDefaultPlace,
            ...enrichmentSection.encodePatch(enrichmentDraft),
            ...aiSection.encodePatch(aiDraft),
            telemetry_enabled: telemetryEnabled,
            telemetry_health_enabled: telemetryHealthEnabled,
            auth_enabled: authEnabled,
            auth_username: authUsername,
            auth_password: authPassword || undefined,
            auth_recovery_email: authRecoveryEmail.trim() || null,
            auth_sso_google_enabled: authEnabled ? authSsoGoogleEnabled : false,
            auth_sso_google_client_id: authSsoGoogleClientId.trim() || null,
            auth_sso_google_client_secret: authSsoGoogleClientSecret || undefined,
            auth_sso_google_allowed_identities: parseIdentityList(authSsoGoogleAllowedIdentities),
            auth_sso_github_enabled: authEnabled ? authSsoGithubEnabled : false,
            auth_sso_github_client_id: authSsoGithubClientId.trim() || null,
            auth_sso_github_client_secret: authSsoGithubClientSecret || undefined,
            auth_sso_github_allowed_identities: parseIdentityList(authSsoGithubAllowedIdentities),
            auth_sso_oidc_enabled: authEnabled ? authSsoOidcEnabled : false,
            auth_sso_oidc_display_name: authSsoOidcDisplayName.trim() || 'OpenID Connect',
            auth_sso_oidc_issuer_url: authSsoOidcIssuerUrl.trim() || null,
            auth_sso_oidc_client_id: authSsoOidcClientId.trim() || null,
            auth_sso_oidc_client_secret: authSsoOidcClientSecret || undefined,
            auth_sso_oidc_clear_client_secret: authSsoOidcClearClientSecret ? true : undefined,
            auth_sso_oidc_scopes: authSsoOidcScopes.trim() || 'openid email profile',
            auth_sso_oidc_group_claim: authSsoOidcGroupClaim.trim() || 'groups',
            auth_sso_oidc_allowed_identities: parseIdentityList(authSsoOidcAllowedIdentities),
            auth_session_expiry_hours: authSessionExpiryHours,
            trusted_proxy_hosts: effectiveTrustedProxyHosts,
            public_access_enabled: publicAccessEnabled,
            public_access_show_camera_names: publicAccessShowCameraNames,
            public_access_show_ai_conversation: publicAccessShowAiConversation,
            public_access_allow_clip_downloads: publicAccessAllowClipDownloads,
            public_access_show_audio: publicAccessShowAudio,
            public_access_show_snapshots: publicAccessShowSnapshots,
            public_access_show_clips: publicAccessShowClips,
            public_access_location_precision: publicAccessLocationPrecision,
            public_access_historical_days_mode: publicAccessHistoricalDaysMode,
            public_access_historical_days: publicAccessHistoricalDays,
            public_access_media_days_mode: publicAccessMediaDaysMode,
            public_access_media_historical_days: publicAccessMediaHistoricalDays,
            public_access_rate_limit_per_minute: publicAccessRateLimitPerMinute,
            public_access_external_base_url: publicAccessExternalBaseUrl.trim() || null,

            // Notifications
            notifications_discord_enabled: discordEnabled,
            notifications_discord_webhook_url: discordWebhook,
            notifications_discord_username: discordUsername,

            notifications_pushover_enabled: pushoverEnabled,
            notifications_pushover_user_key: pushoverUser,
            notifications_pushover_api_token: pushoverToken,
            notifications_pushover_priority: pushoverPriority,
            notifications_pushover_device: pushoverDevice || null,
            notifications_discord_include_snapshot: discordIncludeSnapshot,
            notifications_pushover_include_snapshot: pushoverIncludeSnapshot,
            notifications_telegram_include_snapshot: telegramIncludeSnapshot,

            notifications_telegram_enabled: telegramEnabled,
            notifications_telegram_bot_token: telegramToken,
            notifications_telegram_chat_id: telegramChatId,

            notifications_email_enabled: emailEnabled,
            notifications_email_only_on_end: emailOnlyOnEnd,
            notifications_email_use_oauth: emailUseOAuth,
            notifications_email_oauth_provider: emailOAuthProvider,
            notifications_email_gmail_client_id: emailGmailClientId || null,
            notifications_email_gmail_client_secret: emailGmailClientSecret || undefined,
            notifications_email_outlook_client_id: emailOutlookClientId || null,
            notifications_email_outlook_client_secret: emailOutlookClientSecret || undefined,
            notifications_email_smtp_host: emailSmtpHost,
            notifications_email_smtp_port: emailSmtpPort,
            notifications_email_smtp_username: emailSmtpUsername,
            notifications_email_smtp_password: emailSmtpPassword,
            notifications_email_smtp_use_tls: emailSmtpUseTls,
            notifications_email_from_email: emailFromEmail,
            notifications_email_to_email: emailToEmail,
            notifications_email_include_snapshot: emailIncludeSnapshot,
            notifications_instance_url: instanceUrl,
            notifications_link_target: notifyLinkTarget,

            notification_language: notificationLanguage,
            notifications_filter_species_mode: filterSpeciesMode,
            notifications_filter_species_whitelist: filterSpeciesMode === 'whitelist' ? filterWhitelist : [],
            notifications_filter_species_whitelist_structured: filterSpeciesMode === 'whitelist' ? filterSpeciesEntries : [],
            notifications_filter_species_blacklist_structured: filterSpeciesMode === 'blacklist' ? filterSpeciesEntries : [],
            notifications_filter_min_confidence: filterConfidence,
            notifications_filter_audio_confirmed_only: filterAudioOnly,
            notifications_mode: notifyMode,
            notifications_notify_on_insert: notifyOnInsert,
            notifications_notify_on_update: notifyOnUpdate,
            notifications_delay_until_video: notifyDelayUntilVideo,
            notifications_video_fallback_timeout: notifyVideoFallbackTimeout,
            notifications_notification_cooldown_minutes: notifyCooldownMinutes,
            notifications_camera_offline_enabled: cameraOfflineEnabled,
            notifications_camera_offline_grace_seconds: cameraOfflineGraceSeconds,
            notifications_camera_offline_notify_recovery: cameraOfflineNotifyRecovery,

            ...accessibilitySection.encodePatch(accessibilityDraft),
            ...appearanceSection.encodePatch(appearanceDraft)
        };
    }

    // Values checked here before sending, in the same shape the server uses for a refusal.
    function locallyRefusedFields(): SettingsFieldError[] {
        const refused: SettingsFieldError[] = [];
        // An unreadable size is never saved as some other limit; the saved one stays until it is fixed.
        if (cacheMaxSizeInvalid && cacheMaxSizeMb > 0) {
            refused.push({ field: 'media_cache_max_size_mb', key: 'settings.data.storage_limit_invalid_short', fallback: 'Enter a storage limit from 0.5 to 1024 GB.' });
        }
        if (!Number.isFinite(recordingFrameDelaySeconds) || recordingFrameDelaySeconds < 1 || recordingFrameDelaySeconds > 120) {
            refused.push(rangeFieldError('recording_frame_delay_seconds', 1, 120));
        }
        if (!Number.isFinite(gardenMotionConfidence) || gardenMotionConfidence < 0.5 || gardenMotionConfidence > 0.95) {
            refused.push(rangeFieldError('garden_motion_confidence', 50, 95, '%'));
        }
        if (!Number.isFinite(gardenNamingThreshold) || gardenNamingThreshold < 0.7 || gardenNamingThreshold > 0.99) {
            refused.push(rangeFieldError('garden_naming_threshold', 70, 99, '%'));
        }
        const authSettingsError = validateAuthSettingsSave({
            authEnabled,
            authHasPassword,
            authPassword,
            authPasswordConfirm
        });
        if (authSettingsError) {
            const problem = passwordProblemMessage(authSettingsError);
            refused.push({ field: 'auth_password', key: problem.key, fallback: problem.default });
        }
        return refused;
    }

    function refuse(errors: SettingsFieldError[], payload: SettingsUpdate): void {
        fieldErrors = errors;
        refusedPayload = payload as Record<string, unknown>;
        saveProblem = { key: 'settings.save_bar.refused', fallback: 'Nothing was saved. Correct the highlighted values, then save again.' };
        // Focus stays on Save otherwise, and a refused field in another section would never be seen.
        const first = firstRefusedField(errors.map((error) => error.field), activeSection);
        if (first) void openRefusedField(first);
    }

    async function saveSettings() {
        if (draftConflicts.length > 0) return;
        saving = true;
        saveProblem = null;
        const sent = formNow();
        const payload = editsToSave();
        const refusedHere = locallyRefusedFields();
        if (refusedHere.length > 0) {
            refuse(refusedHere, sent.fields);
            saving = false;
            followWaitingBlockedListsNotice();
            return;
        }
        if (!(await confirmRetentionChange())) {
            saving = false;
            followWaitingBlockedListsNotice();
            return;
        }
        try {
            await updateSettings(withBlockedListsSave(payload, blockedListsLastRead, sent.lists));
            fieldErrors = [];
            forgetKeptDraft();
            // Public access flags are also used outside Settings (guest gating, etc.)
            await authStore.loadStatus();
            // Show what the server stored (it strips a trailing slash, say), and keep anything
            // typed while the save was on its way; that still waits to be saved.
            await loadSettings(true, false, false, sent);
            rereadAfterSave();
            notify('success', $_('notifications.settings_saved'));
            // A saved provider or worker change re-plans the runtime.
            await Promise.all([loadMaintenanceStats(), loadCacheStats(), loadClassifierStatus()]);
        } catch (e) {
            if (e instanceof SettingsSaveRejected && e.fieldErrors.length > 0) {
                refuse(e.fieldErrors, sent.fields);
            } else {
                fieldErrors = [];
                saveProblem = saveFailure(e);
            }
        } finally {
            saving = false;
            followWaitingBlockedListsNotice();
        }
    }

    // A failure that names no field: say nothing was saved and what to try. A server error's own
    // text ("Internal Server Error") is not a reason a person can act on, so it is never shown.
    function saveFailure(error: unknown): { key: string; values?: Record<string, string>; fallback: string } {
        const status = error instanceof ApiRequestError || error instanceof SettingsSaveRejected ? error.status : null;
        const reason = error instanceof Error ? error.message.trim() : '';
        if (status !== null && status >= 400 && status < 500 && reason && !/^HTTP \d+$/.test(reason)) {
            return { key: 'settings.save_bar.refused_reason', values: { reason }, fallback: 'Nothing was saved: {reason}' };
        }
        return {
            key: 'settings.save_bar.failed',
            fallback: 'Nothing was saved because YA-WAMF did not store the settings. Check that the backend is running, then try Save changes again.'
        };
    }

    // Throws away every unsaved edit by putting the saved copy back into the form.
    function discardChanges(): void {
        const saved = settingsStore.settings;
        if (!saved) return;
        applySavedSettings(saved);
        formAsFilled = buildSettingsPayload();
        fieldErrors = [];
        saveProblem = null;
        forgetKeptDraft();
        // The save bar holding focus goes away; the content it described is where focus belongs.
        void tick().then(() => document.querySelector<HTMLElement>('[data-settings-content]')?.focus());
    }

    // Opens the section holding a refused field and puts focus on its input once it has loaded.
    async function openRefusedField(field: string): Promise<void> {
        const section = settingsFieldSection(field);
        if (section && section !== activeSection) openSection(section);
        const place = settingsFieldPlace(field);
        // A closed section either does not render its inputs or keeps them hidden; open every
        // section that holds this one, outermost first, then wait for the part's code to arrive and
        // for the input to take focus.
        disclosures.reveal(place?.disclosures ?? []);
        const inputId = place?.inputId;
        if (!inputId) return;
        const part = settingsFieldPart(field);
        try {
            if (part) await SETTINGS_PART_LOADERS[part]();
        } catch {
            return;
        }
        for (let frame = 0; frame < FIELD_WAIT_FRAMES; frame += 1) {
            await tick();
            const input = document.getElementById(inputId);
            if (input && input.checkVisibility()) {
                input.scrollIntoView({ block: 'center' });
                input.focus({ preventScroll: true });
                return;
            }
            await new Promise((resolve) => requestAnimationFrame(resolve));
        }
    }

    const FOCUSABLE = 'input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';
    const firstControlIn = (root: Element): HTMLElement | null =>
        [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].find((control) => control.checkVisibility()) ?? null;

    /**
     * What takes focus for a search result: the setting's own control. An anchor is a row's label,
     * so the control is the one that label names, or the first one in its row; a group lands on its
     * heading, unless it was opened for its switch.
     */
    function controlFor(anchor: HTMLElement, isGroup: boolean, wantsSwitch: boolean): HTMLElement {
        if (isGroup && !wantsSwitch) return anchor.matches('h2, h3, h4, h5, h6') ? anchor : (anchor.querySelector<HTMLElement>('h3, h4') ?? anchor);
        if (anchor.matches('[data-settings-section]')) return anchor.querySelector<HTMLElement>('header .switch-track') ?? anchor.querySelector<HTMLElement>('h3, h4') ?? anchor;
        if (anchor.matches(FOCUSABLE)) return anchor;
        // What the label names: the control itself where there is one (a group's switch), before a
        // region that is merely named by the same words.
        const labelled = [...document.querySelectorAll<HTMLElement>(`[aria-labelledby~="${CSS.escape(anchor.id)}"]`)].filter((element) => element.checkVisibility());
        const named = labelled.find((element) => element.matches(FOCUSABLE)) ?? labelled[0];
        if (named) {
            const target = named.matches(FOCUSABLE) ? named : firstControlIn(named);
            if (target) return target;
        }
        const row = anchor.closest<HTMLElement>('[data-settings-row]');
        return (row ? firstControlIn(row) : firstControlIn(anchor)) ?? anchor;
    }

    // The setting a search result just opened, marked for a moment so the eye finds it.
    let foundMark: { element: HTMLElement; timer: ReturnType<typeof setTimeout> } | null = null;
    function clearFoundMark(): void {
        if (!foundMark) return;
        clearTimeout(foundMark.timer);
        foundMark.element.removeAttribute('data-settings-found');
        foundMark = null;
    }
    function markFound(element: HTMLElement): void {
        clearFoundMark();
        element.setAttribute('data-settings-found', '');
        foundMark = { element, timer: setTimeout(clearFoundMark, 2600) };
    }

    // Words put beside the switch a result landed on instead of its setting, and read with it.
    let foundNote: { element: HTMLElement; control: HTMLElement; describedBy: string | null; section: SettingsSection } | null = null;
    function clearFoundNote(): void {
        if (!foundNote) return;
        const { element, control, describedBy } = foundNote;
        if (describedBy === null) control.removeAttribute('aria-describedby');
        else control.setAttribute('aria-describedby', describedBy);
        element.remove();
        foundNote = null;
    }
    function showFoundNote(beside: HTMLElement, control: HTMLElement, text: string, section: SettingsSection): void {
        clearFoundNote();
        const element = document.createElement('p');
        element.id = 'settings-found-note';
        element.className = 'mt-3 text-sm text-ink';
        element.setAttribute('data-settings-found-note', '');
        element.textContent = text;
        beside.append(element);
        const describedBy = control.getAttribute('aria-describedby');
        control.setAttribute('aria-describedby', [describedBy, element.id].filter(Boolean).join(' '));
        foundNote = { element, control, describedBy, section };
    }

    // The search landing in progress, and the section it is heading for.
    let searchLanding: AbortController | null = null;
    let searchLandingSection: SettingsSection | null = null;

    // A section opened by anything but the landing itself ends it, as a newer address ends an address
    // landing; the note beside a switch belongs to the section it was shown in.
    $effect(() => {
        const section = activeSection;
        untrack(() => {
            if (searchLanding && searchLandingSection !== section) searchLanding.abort();
            if (foundNote && foundNote.section !== section) clearFoundNote();
        });
    });

    type SettingLanding = { state: 'landed'; marked: HTMLElement; control: HTMLElement } | { state: 'absent' | 'cancelled' };

    /**
     * Opens one indexed setting where it lives and moves focus to it. `absent` when it is not on the
     * page; `cancelled` when the reader moved on first, in which case nothing more is opened, scrolled
     * or focused.
     */
    async function landOnSetting(entry: SettingsSearchEntry, wantsSwitch: boolean, signal: AbortSignal): Promise<SettingLanding> {
        if (signal.aborted) return { state: 'cancelled' };
        const section = settingsSearchSection(entry);
        searchLandingSection = section;
        if (section !== activeSection) openSection(section);
        // More options first, then whatever is closed inside it, so the row is on the page.
        disclosures.reveal(entry.disclosures ?? []);
        const find = (): HTMLElement | null => {
            const element = document.getElementById(entry.anchor);
            return element?.checkVisibility() ? element : null;
        };
        const present = await fieldInOpenedPart(SETTINGS_PART_LOADERS[entry.part], find);
        if (signal.aborted) return { state: 'cancelled' };
        if (!present) return { state: 'absent' };
        // The parts above it are still filling in after a change of section; scrolling before they
        // have their answers would leave the setting sliding away under the reader.
        const root = document.querySelector(`[data-settings-section="${section}"]`);
        if (root) await whenSectionReady({ watch: watchElementSizes(root, document.body), requestsIdle: onRequestsIdle, signal });
        if (signal.aborted) return { state: 'cancelled' };
        const anchor = find();
        if (!anchor) return { state: 'absent' };
        const control = controlFor(anchor, entry.kind === 'group', wantsSwitch);
        if (!control.matches(FOCUSABLE)) control.setAttribute('tabindex', '-1');
        const marked = anchor.closest<HTMLElement>('[data-settings-row]') ?? (anchor.matches('[data-settings-section]') ? (anchor.querySelector<HTMLElement>('header') ?? anchor) : anchor);
        marked.scrollIntoView({ block: 'center', behavior: settingsScrollBehaviour() });
        control.focus({ preventScroll: true });
        markFound(marked);
        return { state: 'landed', marked, control };
    }

    /** A message as the reader's language has it, as plain words. */
    const settingWords = (key: string): string => {
        const message = $json(key);
        return typeof message === 'string' ? messageWords(message) : '';
    };

    /**
     * Opens the setting a search result names. One that is only on the page while a switch is on
     * falls back to that switch, so the reader lands on the step that shows it, with the reason
     * beside it. The reader's own scroll, key or press, another section, or a newer search calls it
     * off, wherever it has got to.
     */
    async function openSearchResult(anchor: string): Promise<SettingsSearchLanding> {
        const entry = settingsSearchEntry(anchor);
        if (!entry) return { landing: 'missing' };
        // Its own handle, not the address landing's: opening the section changes the address, which
        // ends an address landing in progress, and this one has to outlive that.
        cancelLanding();
        searchLanding?.abort();
        clearFoundNote();
        const controller = new AbortController();
        searchLanding = controller;
        const stopListening = listenForReaderIntent(() => controller.abort());
        try {
            const landed = await landOnSetting(entry, false, controller.signal);
            if (landed.state === 'cancelled') return { landing: 'cancelled' };
            if (landed.state === 'landed') return { landing: 'shown' };
            for (let behind = entry.behind ? settingsSearchEntry(entry.behind) : null; behind; behind = behind.behind ? settingsSearchEntry(behind.behind) : null) {
                const onSwitch = await landOnSetting(behind, true, controller.signal);
                if (onSwitch.state === 'cancelled') return { landing: 'cancelled' };
                if (onSwitch.state !== 'landed') continue;
                const note = $_('settings.search.behind', {
                    values: { setting: settingWords(entry.labelKey), switch: settingWords(behind.labelKey) },
                    default: '“{setting}” is shown once “{switch}” is turned on.'
                });
                showFoundNote(onSwitch.marked, onSwitch.control, note, settingsSearchSection(behind));
                return { landing: 'behind', note };
            }
            return {
                landing: 'missing',
                note: $_('settings.search.not_shown', { values: { setting: settingWords(entry.labelKey) }, default: '“{setting}” is not shown on this install.' })
            };
        } finally {
            stopListening();
            if (searchLanding === controller) {
                searchLanding = null;
                searchLandingSection = null;
            }
        }
    }

    async function prepareInaturalistOAuth(): Promise<void> {
        // OAuth must use the credentials currently visible in the form. Persist
        // only this integration so unrelated unsaved settings remain untouched.
        await updateSettings({
            inaturalist_enabled: true,
            inaturalist_client_id: inaturalistClientId,
            inaturalist_client_secret: inaturalistClientSecret
        });
        const refreshed = await fetchSettings();
        settingsStore.update(refreshed);
        inaturalistEnabled = refreshed.inaturalist_enabled ?? true;
        inaturalistClientIdSaved = refreshed.inaturalist_client_id === '***REDACTED***';
        inaturalistClientSecretSaved = refreshed.inaturalist_client_secret === '***REDACTED***';
        if (inaturalistClientIdSaved) inaturalistClientId = '';
        if (inaturalistClientSecretSaved) inaturalistClientSecret = '';
    }

    function setTheme(t: Theme) {
        themeStore.setTheme(t);
    }

    function updateAppearance({ fontTheme, colorTheme, ...choices }: Partial<AppearanceDraft>): void {
        if (fontTheme) themeStore.setFontTheme(fontTheme);
        if (colorTheme) themeStore.setColorTheme(colorTheme);
        appearanceChoices = { ...appearanceChoices, ...choices };
    }

    async function setLanguage(lang: string): Promise<void> {
        if (await setAppLocale(lang)) return;
        notify('error', $_('common.language_load_error', {
                default: 'That language could not be loaded. Check your connection and try again.'
            }));
    }

</script>

{#snippet sectionAside(placement: 'top' | 'side')}
    <SectionAside section={activeSection} {placement} onOpenPart={openPart} onOpenTest={openSectionTest} onOpenHealth={onNavigate ? () => onNavigate('/system-health') : undefined} />
{/snippet}

{#snippet pageNavigation()}
    <SettingsTabs {activeSection} onsectionchange={openSection} onsearch={openSearchResult} unsavedSections={unsavedSummary.sections} {refusedSections} contentId="settings-content" />
{/snippet}

<SettingsPage
    title={$_('settings.title')}
    subtitle={$_('settings.subtitle')}
    sectionTitle={sectionLabel(activeSection)}
    {loading}
    loadFailure={settingsLoadFailed
        ? $_('settings.load_failed', { default: 'Your settings could not be read, so nothing is shown for editing. Check that the YA-WAMF backend is running, then try again.' })
        : null}
    onRetryLoad={() => void loadSettings()}
    {saving}
    onSave={saveSettings}
    onDiscard={discardChanges}
    unsaved={{ count: unsavedSummary.count, tabs: unsavedSummary.sections.map((section) => ({ id: section, label: sectionLabel(section) })) }}
    onOpenTab={openSection}
    {saveProblem}
    refusedFields={standingErrors.map((error) => ({ field: error.field, label: fieldLabelWithSection(error.field) }))}
    onOpenField={openRefusedField}
    conflicts={draftConflicts.map((conflict) => ({ field: conflict.field, label: fieldLabelWithSection(conflict.field), saved: conflictValueText(conflict.saved, $_), mine: conflictValueText(conflict.mine, $_) }))}
    onUseSaved={keepSavedValue}
    onUseMine={keepMyChange}
    restoredNotice={restoredDraft ? $_('settings.save_bar.restored', { default: "You left with unsaved changes. They're still here." }) : null}
    retypeSecrets={restoredSecretNames
        ? $_('settings.save_bar.retype_secrets', { values: { fields: restoredSecretNames }, default: 'Type {fields} again: secrets are not kept when you leave Settings.' })
        : null}
    tabs={pageNavigation}
    aside={sectionAside}
>
    {#snippet children()}
        <UndoneAtRestart variables={settingsStore.settings?.undone_at_restart ?? []} />
        {#if activeSection === 'cameras'}
            <!-- Cameras & connection: Frigate, MQTT and the cameras -->
            <CamerasSection
                bind:frigateUrl
                bind:frigateIngestLabels
                bind:frigateExternalUrl
                bind:mqttServer
                bind:mqttPort
                bind:mqttAuth
                bind:mqttUsername
                bind:mqttPassword
                bind:mqttPasswordSaved
                bind:refillTopic
                bind:selectedCameras
                bind:gardenCameras
                bind:gardenMotionCameras
                {betaGardenAnimals}
                bind:cameraRoles
                bind:nestDedupeMinutes
                bind:classificationImageSource
                bind:recordingFrameDelaySeconds
                bind:clipsEnabled
                bind:recordingClipEnabled
                bind:recordingClipBeforeSeconds
                bind:recordingClipAfterSeconds
                {frigateCameras}
                {frigateCamerasFailed}
                {recordingClipCapability}
                {recordingClipCapabilityLoading}
                {camerasLoading}
                {loadCameras}
                bind:locationAuto
                bind:locationLat
                bind:locationLon
                bind:locationState
                bind:locationCountry
                savedLocation={settingsStore.settings
                                    ? { latitude: settingsStore.settings.location_latitude ?? null, longitude: settingsStore.settings.location_longitude ?? null }
                                    : null}
            />
        {:else if activeSection === 'identification'}
            <!-- Identifying birds: detection, models and Beta features -->
            <IdentificationSection
                bind:threshold
                bind:minConfidence
                bind:trustFrigateSublabel
                bind:writeFrigateSublabel
                bind:personalizedRerankEnabled
                bind:visitGapSeconds
                bind:autoVideoClassification
                bind:videoClassificationDelay
                bind:videoClassificationMaxRetries
                bind:videoClassificationFrames
                bind:blockedLabels
                bind:blockedSpecies
                bind:heldSpecies
                bind:notifyOnHeldSpecies
                savedBlockedNamesKey={JSON.stringify([blockedSpeciesBaseline, blockedLabelsBaseline])}
                {videoCircuitOpen}
                {videoCircuitUntil}
                {videoCircuitFailures}
                onopenlocationsettings={() => void openLocationField()}
                bind:rangeFilterEnabled
                bind:rangeFilterRegionLevel
                onopenebirdsettings={() => void openEbirdField()}
                onopenactivitylog={onNavigate ? () => onNavigate('/system-health') : undefined}
                onopenmanualobservation={onNavigate ? () => onNavigate('/observations/new') : undefined}
                bind:liveWorkerCount
                bind:backgroundWorkerCount
                bind:birdModelRegionOverride
                bind:secondaryModelId
                bind:secondaryModelIdleUnloadSeconds
                bind:birdFinder
                bind:birdFinderProvider
                bind:imageExecutionMode
                bind:inferenceProvider
                bind:strictNonFiniteOutput
                {debugUiEnabled}
                {classifierStatus}
                onrefreshclassifierstatus={loadClassifierStatus}
                onopenmodelevaluation={onNavigate ? () => onNavigate('/diagnostics/model-eval') : undefined}
                bind:enabled={betaGardenAnimals}
                cameras={gardenCameras}
                motionCameras={gardenMotionCameras}
                bind:labels={gardenLabels}
                bind:motionConfidence={gardenMotionConfidence}
                onOpenAlerts={() => void openGardenAlerts()}
                onOpenLocation={() => void openLocationField()}
                bind:automaticNaming={gardenAutomaticNaming}
                bind:namingThreshold={gardenNamingThreshold}
                bind:domesticBirds={gardenDomesticBirds}
                onNavigate={onNavigate ? (path) => onNavigate(path) : undefined}
                onOpenCameras={openCameraSettings}
            />
        {:else if activeSection === 'notifications'}
            <!-- Notifications: when to notify, the channels and Garden's alerts -->
            <NotificationsSection
                bind:notifyMinConfidence={filterConfidence}
                bind:notifyAudioOnly={filterAudioOnly}
                bind:filterSpeciesMode
                bind:filterSpeciesEntries
                bind:legacySpeciesWhitelist={filterWhitelist}
                bind:notifyMode
                bind:notifyOnInsert
                bind:notifyOnUpdate
                bind:notifyDelayUntilVideo
                bind:notifyVideoFallbackTimeout
                bind:notifyCooldownMinutes
                bind:cameraOfflineEnabled
                bind:cameraOfflineGraceSeconds
                bind:cameraOfflineNotifyRecovery
                bind:discordEnabled
                bind:discordWebhook
                bind:discordWebhookSaved
                bind:discordBotName={discordUsername}
                bind:discordIncludeSnapshot
                bind:pushoverEnabled
                bind:pushoverUserKey={pushoverUser}
                bind:pushoverUserSaved
                bind:pushoverApiToken={pushoverToken}
                bind:pushoverTokenSaved
                bind:pushoverPriority
                bind:pushoverDevice
                bind:pushoverIncludeSnapshot
                bind:telegramEnabled
                bind:telegramBotToken={telegramToken}
                bind:telegramTokenSaved
                bind:telegramChatId
                bind:telegramChatIdSaved
                bind:telegramIncludeSnapshot
                bind:notificationLanguage
                bind:emailEnabled
                bind:emailUseOAuth
                bind:emailConnectedEmail
                bind:emailOAuthProvider
                bind:emailGmailClientId
                bind:emailGmailClientSecret
                bind:emailGmailClientSecretSaved
                bind:emailOutlookClientId
                bind:emailOutlookClientSecret
                bind:emailOutlookClientSecretSaved
                bind:emailOnlyOnEnd
                bind:emailSmtpHost
                bind:emailSmtpPort
                bind:emailSmtpUseTls
                bind:emailSmtpUsername
                bind:emailSmtpPassword
                bind:emailSmtpPasswordSaved
                bind:emailFromEmail
                bind:emailToEmail
                bind:emailIncludeSnapshot
                bind:instanceUrl
                bind:linkTarget={notifyLinkTarget}
                {frigateExternalUrl}
                onOpenConnection={() => void openFrigatePublicUrl()}
                gardenBeta={betaGardenAnimals}
                bind:gardenNotificationsEnabled
                bind:gardenNotificationsUseBirdChannels
                bind:gardenNotificationChannels
                bind:gardenNotificationsIncludePhoto
                {sendTestEmail}
                {initiateGmailOAuth}
                {initiateOutlookOAuth}
                {disconnectEmailOAuth}
                onActionFeedback={handleActionFeedback}
            />
        {:else if activeSection === 'integrations'}
            <!-- Integrations: BirdNET-Go, the weather, eBird, iNaturalist, BirdWeather and AI -->
            <IntegrationsSection
                weatherUnitSystem={locationWeatherUnitSystem}
                bind:birdweatherEnabled
                bind:birdweatherStationToken
                bind:birdweatherStationTokenSaved
                bind:haWeatherEnabled
                bind:haWeatherBaseUrl
                bind:haWeatherAccessToken
                bind:haWeatherAccessTokenSaved
                bind:haWeatherEntity
                bind:haWeatherTemperatureEntity
                bind:haWeatherWindSpeedEntity
                bind:haWeatherWindDirectionEntity
                bind:haWeatherCloudCoverEntity
                bind:haWeatherPrecipitationEntity
                bind:haWeatherRainEntity
                bind:haWeatherSnowfallEntity
                bind:haWeatherIlluminanceEntity
                bind:ebirdEnabled
                bind:ebirdApiKey
                bind:ebirdApiKeySaved
                bind:ebirdDefaultRadiusKm
                bind:ebirdDefaultDaysBack
                bind:ebirdMaxResults
                bind:ebirdLocale
                bind:inaturalistEnabled
                bind:inaturalistClientId
                bind:inaturalistClientSecret
                bind:inaturalistClientIdSaved
                bind:inaturalistClientSecretSaved
                bind:inaturalistDefaultLat
                bind:inaturalistDefaultLon
                bind:inaturalistDefaultPlace
                bind:inaturalistConnectedUser
                {locationLat}
                {locationLon}
                {prepareInaturalistOAuth}
                initiateInaturalistOAuth={initiateInaturalistOAuth}
                disconnectInaturalistOAuth={disconnectInaturalistOAuth}
                refreshInaturalistStatus={async () => {
                                    // Only the connection changed; other edits still wait to be saved.
                                    await loadSettings(true, false, false, {
                                        fields: formAsFilled,
                                        lists: { labels: blockedLabelsBaseline, species: blockedSpeciesBaseline, held: heldSpeciesBaseline },
                                        secrets: NO_SECRETS
                                    });
                                }}
                exportEbirdCsv={exportEbirdCsv}
                onActionFeedback={handleActionFeedback}
                bind:birdnetEnabled
                bind:birdnetUrl
                bind:birdnetExternalUrl
                bind:audioTopic
                bind:audioBufferHours
                bind:audioCorrelationWindowSeconds
                bind:cameraAudioMapping
                {birdnetSourceOptions}
                {loadingBirdnetSources}
                {birdnetSourcesError}
                {availableCameras}
                enrichmentDraft={enrichmentDraft}
                onOpenEbird={() => void openEbirdField()}
                aiDraft={aiDraft}
                onAiChange={(edit: Partial<AiDraft>) => (aiDraft = editAiDraft(aiDraft, edit))}
                onOpenPart={openPart}
            />
        {:else if activeSection === 'access'}
            <!-- Access & privacy: sign-in, guest access and telemetry -->
            <AccessSection
                bind:authEnabled
                bind:authUsername
                bind:authHasPassword
                bind:authPassword
                bind:authPasswordConfirm
                bind:authRecoveryEmail
                {passwordResetEmailReady}
                bind:authSsoGoogleEnabled
                bind:authSsoGoogleClientId
                bind:authSsoGoogleClientSecret
                bind:authSsoGoogleClientSecretSaved
                bind:authSsoGoogleAllowedIdentities
                bind:authSsoGithubEnabled
                bind:authSsoGithubClientId
                bind:authSsoGithubClientSecret
                bind:authSsoGithubClientSecretSaved
                bind:authSsoGithubAllowedIdentities
                bind:authSsoOidcEnabled
                bind:authSsoOidcDisplayName
                bind:authSsoOidcIssuerUrl
                bind:authSsoOidcClientId
                bind:authSsoOidcClientSecret
                bind:authSsoOidcClientSecretSaved
                bind:authSsoOidcClearClientSecret
                bind:authSsoOidcScopes
                bind:authSsoOidcGroupClaim
                bind:authSsoOidcAllowedIdentities
                {ssoBaseUrl}
                bind:authSessionExpiryHours
                bind:trustedProxyHosts
                bind:trustedProxyHostsSuggested
                bind:newTrustedProxyHost
                bind:publicAccessEnabled
                bind:publicAccessShowCameraNames
                bind:publicAccessShowAiConversation
                bind:publicAccessAllowClipDownloads
                bind:publicAccessShowAudio
                bind:publicAccessShowSnapshots
                bind:publicAccessShowClips
                bind:publicAccessLocationPrecision
                bind:publicAccessHistoricalDaysMode
                bind:publicAccessHistoricalDays
                bind:publicAccessMediaDaysMode
                bind:publicAccessMediaHistoricalDays
                bind:publicAccessRateLimitPerMinute
                bind:publicAccessExternalBaseUrl
                retentionDays={retentionDays}
                addTrustedProxyHost={addTrustedProxyHost}
                removeTrustedProxyHost={removeTrustedProxyHost}
                acceptTrustedProxySuggestions={acceptTrustedProxySuggestions}
                bind:telemetryEnabled
                bind:telemetryHealthEnabled
                {telemetryInstallationId}
                {telemetryPlatform}
                {telemetryPayloadPreview}
                {versionInfo}
            />
        {:else if activeSection === 'storage'}
            <!-- Storage & upkeep: data and maintenance -->
            <StorageSection
                bind:retentionDays
                bind:frigateMissingBehavior
                bind:autoPurgeMissingClips
                bind:autoPurgeMissingSnapshots
                bind:cacheClips
                bind:cacheHighQualityEventSnapshots
                bind:cacheHighQualityEventSnapshotJpegQuality
                bind:cacheRetentionDays
                bind:cachePerSpeciesMaximum
                bind:cacheMaxSizeMb
                bind:cacheMaxSizeInvalid
                bind:cacheAutomaticMultiBirdScan
                bind:cacheBirdScanMode
                bind:cachePerSpeciesMinimum
                {maintenanceStats}
                {retentionNote}
                {cacheStats}
                {cacheStatsError}
                {cacheStatsLoading}
                onRetryCacheStats={loadCacheStats}
                {classifierStatus}
                {cleaningUp}
                {purgingMissingMedia}
                {cleaningCache}
                {exportingConfigBackup}
                {importingConfigBackup}
                {configImportFeedback}
                {handleCleanup}
                {handlePurgeMissingMedia}
                {handleCacheCleanup}
                {handleExportConfigBackup}
                {handleImportConfigBackup}
                bind:maintenanceMaxConcurrent
                bind:autoAnalyzeUnknowns
                bind:autoAnalyzeUnknownsTime
                bind:backfillDateRange
                bind:backfillStartDate
                bind:backfillEndDate
                {backfillCustomError}
                {backfillCustomValid}
                {clearingFavorites}
                {backfilling}
                {backfillResult}
                {backfillTotal}
                {weatherBackfilling}
                {weatherBackfillResult}
                {weatherBackfillTotal}
                {taxonomyStatus}
                {syncingTaxonomy}
                {timezoneRepairPreview}
                {previewingTimezoneRepair}
                {applyingTimezoneRepair}
                {resettingDatabase}
                {clearingFeedback}
                {clearingFeedbackSource}
                analyzingUnknowns={unknownAnalysisStore.starting}
                {analysisStatus}
                {analysisTotal}
                {handleClearFavorites}
                {handleStartTaxonomySync}
                {handlePreviewTimezoneRepair}
                {handleApplyTimezoneRepair}
                {handleBackfill}
                {handleWeatherBackfill}
                handleAnalyzeUnknowns={() => unknownAnalysisStore.start()}
                {handleResetDatabase}
                {handleClearFeedback}
            />
        {:else if activeSection === 'display'}
            <!-- Display: appearance and accessibility -->
            <DisplaySection
                {currentTheme}
                currentLocale={$locale || 'en'}
                {appearanceDraft}
                onAppearanceChange={updateAppearance}
                {setTheme}
                {setLanguage}
                {accessibilityDraft}
                onAccessibilityChange={(patch: Partial<AccessibilityDraft>) => (accessibilityDraft = { ...accessibilityDraft, ...patch })}
                bind:locationWeatherUnitSystem
            />
        {/if}
    {/snippet}
</SettingsPage>
