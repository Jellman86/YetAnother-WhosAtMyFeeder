import {
    createSessionCookie,
    exchangeSsoCode,
    fetchAuthStatus,
    getAuthToken,
    login as apiLogin,
    logout as apiLogout,
    setAuthToken,
    setInitialPassword,
    type SsoProvider
} from '../api';
import type { SsoErrorSlug } from '../utils/auth-fragment';
import {
    getTemperatureUnitForSystem,
    resolveWeatherUnitSystem,
    type WeatherUnitSystem
} from '../utils/weather-units';
import { normalizeGuestRateLimit } from '../app/public-refresh-budget';
import { StaleTracker } from '../utils/stale_tracker';
import { refreshCoordinator } from './refresh_coordinator.svelte';
import { isNewSession, type SessionFacts } from './auth-session';

class AuthStore {
    authRequired = $state(false);
    publicAccessEnabled = $state(false);
    publicAccessRateLimitPerMinute = $state(30);
    publicAccessShowAiConversation = $state(false);
    publicAccessAllowClipDownloads = $state(false);
    publicAccessShowAudio = $state(true);
    publicAccessShowSnapshots = $state(true);
    publicAccessShowClips = $state(true);
    gardenAnimalsEnabled = $state(false);
    needsInitialSetup = $state(false);
    isAuthenticated = $state(false);
    username = $state<string | null>(null);
    /** The owner's profile picture version from the status call; null without one or for a guest. */
    avatarVersion = $state<number | null>(null);
    statusLoaded = $state(false);
    statusHealthy = $state(false);
    statusLoading = $state(false);
    private _statusPromise: Promise<void> | null = null;
    private _statusRequestId = 0;
    token = $state(getAuthToken());
    httpsWarning = $state(false);
    passwordResetAvailable = $state(false);
    ssoProviders = $state<SsoProvider[]>([]);
    ssoOidcDisplayName = $state<string | null>(null);
    pendingResetToken = $state<string | null>(null);
    ssoError = $state<SsoErrorSlug | null>(null);
    forceLogin = $state(false);
    birdnetEnabled = $state(false);
    llmEnabled = $state(false);
    llmReady = $state(false);
    ebirdEnabled = $state(false);
    ebirdDefaultRadiusKm = $state(25);
    inaturalistEnabled = $state(false);
    enrichmentMode = $state("per_enrichment");
    enrichmentSingleProvider = $state("wikipedia");
    enrichmentSummarySource = $state("wikipedia");
    enrichmentSightingsSource = $state("disabled");
    enrichmentSeasonalitySource = $state("disabled");
    enrichmentRaritySource = $state("disabled");
    enrichmentLinksSources = $state<string[]>(["wikipedia", "inaturalist"]);
    displayCommonNames = $state(true);
    scientificNamePrimary = $state(false);
    liveAnnouncements = $state(true);
    // A guest is refused /api/settings, so these arrive with auth status or not
    // at all. Both default off: either one changes the whole interface.
    highContrast = $state(false);
    dyslexiaFont = $state(false);
    reducedMotion = $state(false);
    locationWeatherUnitSystem = $state<WeatherUnitSystem>("metric");
    locationTemperatureUnit = $state("celsius");
    dateFormat = $state("locale");
    timeFormat = $state("locale");
    // The Explorer's install default. A guest is refused /api/settings, so this
    // is the only route by which the owner's choice reaches a public visitor.
    explorerView = $state<'cards' | 'list'>('cards');
    /**
     * Changes on every sign-in, sign-out, expired session and owner or guest switch, and on
     * nothing else. Work tied to one session (a kept Settings draft) is bound to this rather than
     * to the token, so no credential is ever copied into it.
     */
    sessionGeneration = $state(0);
    private readonly sessionListeners = new Set<() => void>();
    private lastSession: SessionFacts | null = null;
    private readonly staleTracker = new StaleTracker(300_000); // 5 minutes
    private _isRefreshing = false;

    // Owner-only UI must stay locked until auth status has loaded successfully.
    hasOwnerAccess = $derived(this.statusLoaded && this.statusHealthy && (this.isAuthenticated || !this.authRequired));
    canModify = $derived(this.hasOwnerAccess);
    isGuest = $derived(this.statusLoaded && this.statusHealthy && this.authRequired && !this.isAuthenticated && this.publicAccessEnabled);
    showSettings = $derived(this.hasOwnerAccess);
    canViewAiConversation = $derived(this.hasOwnerAccess || (this.isGuest && this.publicAccessShowAiConversation));
    // Audio is the owner's to share (#291): a guest sees the audio surfaces
    // only when the switch is on.
    canViewAudio = $derived(this.hasOwnerAccess || !this.isGuest || this.publicAccessShowAudio);
    // Visitors browse confirmed Garden animals beside birds while the owner has Garden animals on.
    guestCanViewGarden = $derived(this.isGuest && this.gardenAnimalsEnabled);

    constructor() {
        // Status is loaded via loadStatus()
        refreshCoordinator.register(() => this.refreshIfStale());
    }

    /** Calls `listener` each time the session changes; returns the unsubscribe. */
    onSessionChange(listener: () => void): () => void {
        this.sessionListeners.add(listener);
        return () => this.sessionListeners.delete(listener);
    }

    private sessionFacts(): SessionFacts {
        return {
            authRequired: this.authRequired,
            isAuthenticated: this.isAuthenticated,
            username: this.username,
            hasOwnerAccess: this.hasOwnerAccess,
            hasToken: this.token !== null
        };
    }

    // `begun` marks a sign-in or sign-out, a new session whatever the facts say.
    private noteSession(begun = false): void {
        const now = this.sessionFacts();
        if (begun || (this.lastSession !== null && isNewSession(this.lastSession, now))) {
            this.sessionGeneration += 1;
            for (const listener of this.sessionListeners) listener();
        }
        this.lastSession = now;
    }

    requestLogin() {
        this.forceLogin = true;
    }

    cancelLogin() {
        this.forceLogin = false;
        this.pendingResetToken = null;
        this.ssoError = null;
    }

    openPasswordReset(token: string | null = null) {
        this.pendingResetToken = token;
        this.ssoError = null;
        this.forceLogin = true;
    }

    clearPendingResetToken() {
        this.pendingResetToken = null;
    }

    setSsoError(code: SsoErrorSlug | null) {
        this.ssoError = code;
    }

    async loadStatus(): Promise<void> {
        if (this._statusPromise) return this._statusPromise;
        return this._runLoadStatus();
    }

    private _runLoadStatus(): Promise<void> {
        const requestId = ++this._statusRequestId;
        this.statusLoading = true;
        const run = (async () => {
            try {
                const status = await fetchAuthStatus();
                if (requestId !== this._statusRequestId) return;
                this.authRequired = status.auth_required;
                this.publicAccessEnabled = status.public_access_enabled;
                this.publicAccessRateLimitPerMinute = normalizeGuestRateLimit(status.public_access_rate_limit_per_minute);
                this.publicAccessShowAiConversation = status.public_access_show_ai_conversation ?? false;
                this.publicAccessShowAudio = status.public_access_show_audio ?? true;
                this.publicAccessShowSnapshots = status.public_access_show_snapshots ?? true;
                this.publicAccessShowClips = status.public_access_show_clips ?? true;
                this.gardenAnimalsEnabled = status.garden_animals_enabled ?? false;
                this.publicAccessAllowClipDownloads = status.public_access_allow_clip_downloads ?? false;
                this.needsInitialSetup = status.needs_initial_setup ?? false;
                this.isAuthenticated = status.is_authenticated;
                if (this.token && status.is_authenticated) {
                    // Media loads with the session cookie, not a token in the URL. A browser
                    // that signed in before the cookie existed still needs one attached.
                    void createSessionCookie().catch(() => undefined);
                }
                this.username = status.username ?? null;
                this.avatarVersion = status.avatar_version ?? null;
                this.httpsWarning = status.https_warning ?? false;
                this.passwordResetAvailable = status.password_reset_available ?? false;
                this.ssoProviders = (status.sso_providers ?? []).filter(
                    (provider): provider is SsoProvider =>
                        provider === 'google' || provider === 'github' || provider === 'oidc'
                );
                this.ssoOidcDisplayName = status.sso_oidc_display_name ?? null;
                this.birdnetEnabled = status.birdnet_enabled ?? false;
                this.llmEnabled = status.llm_enabled ?? false;
                this.llmReady = status.llm_ready ?? false;
                this.ebirdEnabled = status.ebird_enabled ?? false;
                this.ebirdDefaultRadiusKm = status.ebird_default_radius_km ?? 25;
                this.inaturalistEnabled = status.inaturalist_enabled ?? false;
                this.enrichmentMode = status.enrichment_mode ?? "per_enrichment";
                this.enrichmentSingleProvider = status.enrichment_single_provider ?? "wikipedia";
                this.enrichmentSummarySource = status.enrichment_summary_source ?? "wikipedia";
                this.enrichmentSightingsSource = status.enrichment_sightings_source ?? "disabled";
                this.enrichmentSeasonalitySource = status.enrichment_seasonality_source ?? "disabled";
                this.enrichmentRaritySource = status.enrichment_rarity_source ?? "disabled";
                this.enrichmentLinksSources = status.enrichment_links_sources ?? ["wikipedia", "inaturalist"];
                this.displayCommonNames = status.display_common_names ?? true;
                this.scientificNamePrimary = status.scientific_name_primary ?? false;
                this.liveAnnouncements = status.accessibility_live_announcements ?? true;
                this.highContrast = status.accessibility_high_contrast ?? false;
                this.dyslexiaFont = status.accessibility_dyslexia_font ?? false;
                this.reducedMotion = status.accessibility_reduced_motion ?? false;
                this.locationWeatherUnitSystem = resolveWeatherUnitSystem(
                    status.location_weather_unit_system,
                    status.location_temperature_unit
                );
                this.locationTemperatureUnit = getTemperatureUnitForSystem(this.locationWeatherUnitSystem);
                this.dateFormat = status.date_format ?? "locale";
                this.timeFormat = status.time_format ?? "locale";
                this.explorerView = status.appearance_explorer_view === 'list' ? 'list' : 'cards';
                this.statusHealthy = true;
                this.staleTracker.touch();
            } catch (err) {
                if (requestId !== this._statusRequestId) return;
                console.error('Failed to load auth status', err);
                // Fail closed on auth-status errors so owner-only UI never leaks.
                this.authRequired = true;
                this.publicAccessEnabled = false;
                this.publicAccessShowAiConversation = false;
                this.publicAccessAllowClipDownloads = false;
                this.isAuthenticated = false;
                this.username = null;
                this.passwordResetAvailable = false;
                this.ssoProviders = [];
                this.ssoOidcDisplayName = null;
                this.statusHealthy = false;
            } finally {
                if (requestId === this._statusRequestId) {
                    this.token = getAuthToken();
                    this.statusLoaded = true;
                    this.statusLoading = false;
                    this._statusPromise = null;
                    this.noteSession();
                }
            }
        })();
        this._statusPromise = run;
        return run;
    }

    async refreshIfStale(): Promise<void> {
        if (this._isRefreshing || !this.staleTracker.isStale()) return;
        this._isRefreshing = true;
        try {
            await this.loadStatus();
        } finally {
            this._isRefreshing = false;
        }
    }

    async login(username: string, password: string) {
        await apiLogin(username, password);
        this.token = getAuthToken();
        this.ssoError = null;
        this.pendingResetToken = null;
        this.forceLogin = false;
        this.noteSession(true);
        await this.loadStatus();
    }

    async completeSsoLogin(code: string) {
        await exchangeSsoCode(code);
        this.token = getAuthToken();
        this.ssoError = null;
        this.pendingResetToken = null;
        this.forceLogin = false;
        this.noteSession(true);
        await this.loadStatus();
    }

    async logout() {
        await apiLogout();
        this.staleTracker.reset();
        this.token = null;
        this.noteSession(true);
        await this.loadStatus();
    }

    async completeInitialSetup(options: { username: string; password: string | null; enableAuth: boolean }) {
        await setInitialPassword(options);
        this.token = getAuthToken();
        this.noteSession(true);
        await this.loadStatus();
    }

    handleAuthError(): Promise<void> {
        setAuthToken(null);
        this.token = null;
        this.isAuthenticated = false;
        this.noteSession(true);
        // Always start a fresh status check so callers awaiting this or loadStatus()
        // see the updated auth requirements (for example when auth was just enabled).
        return this._runLoadStatus();
    }
}

export const authStore = new AuthStore();
