import { test, expect, type Page, type Route } from '@playwright/test';

// The real wizard (FirstRunWizard / WizardShell, the shared store and the typed API
// client) against a stateful fake of the backend routes it calls. The fake mirrors the
// server contract the wizard depends on: partial settings writes, the activation gate
// (validated models only, recommended provider saved on activation), and the
// compatibility-only evaluation run with its device matrix.

const DINO = 'dinov2_b14_inat21_metadata_336';
const MOBILENET = 'mobilenet_v2_birds';
const BROKEN = 'broken_install';
const CROP_DETECTOR = 'bird_crop_detector';
const RUN_ID = '20261010-120000';
// Fictional mid-ocean coordinates: never a real feeder.
const LAT = '12.5';
const LON = '-45.25';

type Json = Record<string, unknown>;

const PROVIDER_ORDER = ['intel_npu', 'intel_gpu', 'intel_cpu', 'cpu'];

function metadata(id: string, overrides: Json = {}): Json {
    return {
        id, name: id, description: 'Fixture classifier', architecture: 'fixture', accuracy_tier: 'Experimental',
        download_url: `https://example.invalid/${id}.onnx`, labels_url: '', file_size_mb: 10,
        inference_speed: 'Measured per host', recommended_for: 'Fixture hosts.', taxonomy_scope: 'birds_only',
        tier: 'small', artifact_kind: 'classifier', runtime: 'onnx', status: 'stable',
        supported_inference_providers: ['cpu', 'intel_cpu'],
        ...overrides
    };
}

const MODELS: Record<string, Json> = {
    [MOBILENET]: metadata(MOBILENET, { name: 'MobileNet V2 birds', tier: 'cpu_only' }),
    [DINO]: metadata(DINO, {
        name: 'DINOv2 B/14 with location', tier: 'large', status: 'experimental', taxonomy_scope: 'wildlife_wide',
        estimated_ram_mb: 2048, file_size_mb: 456.5,
        candidate_inference_providers: ['cpu', 'intel_cpu', 'cuda', 'intel_gpu', 'intel_npu'],
        preprocessing: { metadata_input: 'inat2021_location_v1' }
    }),
    [BROKEN]: metadata(BROKEN, { name: 'Broken install', tier: 'medium' }),
    [CROP_DETECTOR]: metadata(CROP_DETECTOR, { name: 'Bird Crop Detector', artifact_kind: 'crop_detector' }),
    small_birds: metadata('small_birds', { name: 'Small Birds', region_variants: { eu: {}, na: {} }, default_region: 'na' })
};

interface InstalledEntry {
    id: string;
    ready: boolean;
    reason: string;
    validated: boolean;
    validated_inference_providers: string[];
    provider_preference_order: string[];
    preferred_inference_provider: string | null;
}

interface RecordedRequest {
    method: string;
    path: string;
    body: Json | null;
}

interface FakeOptions {
    firstRun?: boolean;
    activeModelId?: string;
    installed?: Partial<InstalledEntry>[];
    settings?: Json;
}

class FakeBackend {
    needsInitialSetup: boolean;
    authEnabled = false;
    activeModelId: string;
    installed: InstalledEntry[];
    settings: Json;
    requests: RecordedRequest[] = [];
    unexpected: string[] = [];
    allowExtraReads = false;
    frigateTestFails = false;
    /** The cause code the broker test answers with, when it fails. */
    mqttFailure: string | null = null;
    evalWarnings: Json[] = [];
    frigateConfigFails = false;
    /** Weights on disk, labels unreadable: the server reports the classifier could not load. */
    modelFailedToLoad = false;
    /** Downloads and hardware checks the server reports as in progress, whoever started them. */
    activity: Json = {};
    /** Fields laid over the classifier's report, to make one the readiness fixture names. */
    statusOverride: Json = {};
    /** While set, Frigate's camera list does not answer: a Frigate that is down hangs like this. */
    frigateConfigHeld: Promise<void> | null = null;
    downloadDone = false;
    evalState: 'idle' | 'running' | 'done' | 'error' = 'idle';
    evalError = '';
    evalFailedProviders: string[] = [];
    evalModelId = '';
    activationError: string | null = null;
    settingsError: string | null = null;
    downloadError: string | null = null;
    /** What the server last measured of the saved broker and Frigate: null when not yet measured. */
    connectionReading: 'connected' | 'unreachable' | null = null;
    reverseGeocodeFails = false;
    reverseGeocodeResult: Json = { state: 'Oregon', country: 'United States', place_guess: 'Oregon, United States' };
    reverseGeocodeDelayMs = 0;
    notificationsIncomplete = false;

    constructor(options: FakeOptions = {}) {
        this.needsInitialSetup = options.firstRun ?? false;
        this.activeModelId = options.activeModelId ?? MOBILENET;
        this.installed = (options.installed ?? [{ id: MOBILENET }]).map((entry) => ({
            ready: true,
            reason: 'ready',
            validated: true,
            validated_inference_providers: ['cpu', 'intel_cpu'],
            provider_preference_order: ['intel_cpu', 'cpu'],
            preferred_inference_provider: 'intel_cpu',
            id: '',
            ...entry
        }));
        this.settings = {
            frigate_url: '', frigate_external_url: '', mqtt_server: '', mqtt_port: 1883, mqtt_auth: false, mqtt_username: '',
            cameras: [], camera_roles: {}, inference_provider: 'auto', classification_threshold: 0.6,
            location_latitude: null, location_longitude: null, location_state: null, location_country: null,
            location_automatic: true, location_weather_unit_system: 'metric',
            birdweather_station_token: '***REDACTED***',
            media_cache_high_quality_event_snapshots: true, media_cache_max_size_mb: 0,
            birdnet_enabled: false, birdnet_url: '', ha_weather_enabled: false,
            ebird_enabled: false, ebird_locale: 'en', notification_language: 'en',
            inaturalist_enabled: false, birdweather_enabled: false, llm_enabled: false,
            telemetry_enabled: false, telemetry_health_enabled: false,
            ...options.settings
        };
    }

    posts(path: string): Json[] {
        return this.requests.filter((r) => r.method === 'POST' && r.path === path).map((r) => r.body ?? {});
    }

    settingsWrites(): Json[] {
        return this.posts('/api/settings');
    }

    requestIndex(predicate: (request: RecordedRequest) => boolean): number {
        return this.requests.findIndex(predicate);
    }

    finishEval(failedProviders: string[] = []): void {
        this.evalFailedProviders = failedProviders;
        this.evalState = 'done';
        const passed = PROVIDER_ORDER.filter((p) => !failedProviders.includes(p));
        const entry = this.installed.find((m) => m.id === this.evalModelId);
        if (entry) {
            entry.validated = true;
            entry.validated_inference_providers = [...passed].reverse();
            entry.provider_preference_order = passed;
            entry.preferred_inference_provider = passed[0] ?? null;
        }
    }

    failEval(message: string): void {
        this.evalState = 'error';
        this.evalError = message;
    }

    /** The server's one reading of whether the running model's files are here. */
    private activeModelInstalled(): boolean {
        return this.installed.some((m) => m.id === this.activeModelId && m.ready);
    }

    private status(): Json {
        const active = this.installed.find((m) => m.id === this.activeModelId);
        return {
            loaded: !this.modelFailedToLoad, error: this.modelFailedToLoad ? 'labels.txt: No such file or directory' : null, labels_count: 100, enabled: true,
            active_model_id: this.activeModelId, effective_model_id: this.activeModelId,
            active_model_installed: this.activeModelInstalled(),
            image_flavor: 'intel', runtime_source: this.modelFailedToLoad ? 'in_process' : 'worker',
            available_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
            host_available_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
            packaged_inference_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
            intel_gpu_available: true, intel_npu_available: true, cuda_available: false,
            selected_provider: this.settings.inference_provider, active_provider: 'intel_cpu',
            provider_preference_order: active?.provider_preference_order ?? [],
            active_model_validated_providers: active?.validated_inference_providers ?? [],
            validated_provider_preference_order: active?.provider_preference_order ?? [],
            ...this.statusOverride
        };
    }

    private installedResponse(): Json[] {
        return this.installed.map((m) => ({
            ...m,
            path: `/data/models/${m.id}/model.onnx`,
            labels_path: `/data/models/${m.id}/labels.txt`,
            is_active: m.id === this.activeModelId,
            validation_reason: m.validated ? 'validated' : 'not_validated',
            metadata: MODELS[m.id]
        }));
    }

    private setupState(): Json {
        const s = this.settings;
        const cameras = (s.cameras as string[]) ?? [];
        const place = [s.location_state, s.location_country].filter((v): v is string => typeof v === 'string' && v.trim() !== '').join(', ');
        const hasCoords = typeof s.location_latitude === 'number' && typeof s.location_longitude === 'number';
        const locationSection = s.location_automatic !== false
            ? place
                ? { id: 'location', status: 'ok', detail_code: 'location_auto_resolved', detail_values: { place } }
                : { id: 'location', status: 'ok', detail_code: 'location_auto' }
            : hasCoords
                ? place
                    ? { id: 'location', status: 'ok', detail_code: 'location_manual_place', detail_values: { place } }
                    : { id: 'location', status: 'ok', detail_code: 'location_manual_coords', detail_values: { coords: `${Number(s.location_latitude).toFixed(2)}, ${Number(s.location_longitude).toFixed(2)}` } }
                : { id: 'location', status: 'attention', detail_code: 'location_missing' };

        const incompleteIntegrations: string[] = [];
        const settingsTargets: string[] = [];
        if (this.notificationsIncomplete) incompleteIntegrations.push('Notifications');
        if (s.ha_weather_enabled && !(s.ha_weather_base_url && s.ha_weather_access_token && s.ha_weather_entity)) {
            incompleteIntegrations.push('Home Assistant weather');
        }
        if (s.ebird_enabled && !s.ebird_api_key) incompleteIntegrations.push('eBird');
        if (s.inaturalist_enabled && !(s.inaturalist_client_id && s.inaturalist_client_secret)) incompleteIntegrations.push('iNaturalist');
        if (s.birdweather_enabled && !s.birdweather_station_token) incompleteIntegrations.push('BirdWeather');
        if (s.llm_enabled && !s.llm_api_key) incompleteIntegrations.push('AI analysis');
        if (incompleteIntegrations.some((name) => name !== 'Notifications')) settingsTargets.push('integrations');
        if (incompleteIntegrations.includes('Notifications')) settingsTargets.push('notifications');

        const integrationsSection = incompleteIntegrations.length > 0
            ? {
                id: 'integrations',
                status: 'attention',
                detail_code: 'integrations_incomplete',
                detail_values: {
                    incomplete: incompleteIntegrations.join(', '),
                    configured: '',
                    ...(settingsTargets.length ? { settings_targets: settingsTargets.join(',') } : {})
                }
            }
            : { id: 'integrations', status: 'optional', detail_code: 'integrations_none' };

        return {
            initial_setup_complete: !this.needsInitialSetup,
            sections: [
                this.needsInitialSetup
                    ? { id: 'account', status: 'attention', detail_code: 'account_not_configured' }
                    : this.authEnabled
                      ? { id: 'account', status: 'ok', detail_code: 'account_password_protected' }
                      : { id: 'account', status: 'optional', detail_code: 'account_auth_disabled' },
                !(s.frigate_url && s.mqtt_server)
                    ? { id: 'connection', status: 'attention', detail_code: 'connection_missing', detail_values: { items: 'frigate_url,mqtt_broker' } }
                    : this.connectionReading === 'unreachable'
                      ? { id: 'connection', status: 'attention', detail_code: 'connection_unreachable', detail_values: { items: 'mqtt,frigate' } }
                      : this.connectionReading === 'connected'
                        ? { id: 'connection', status: 'ok', detail_code: 'connection_connected', detail_values: { url: String(s.frigate_url) } }
                        : { id: 'connection', status: 'ok', detail_code: 'connection_ready', detail_values: { url: String(s.frigate_url) } },
                cameras.length
                    ? { id: 'cameras', status: 'ok', detail_code: 'cameras_count', detail_values: { count: cameras.length } }
                    : { id: 'cameras', status: 'ok', detail_code: 'cameras_all' },
                locationSection,
                this.modelFailedToLoad
                    ? { id: 'model', status: 'attention', detail_code: 'model_failed', detail_values: { model: String(MODELS[this.activeModelId]?.name ?? this.activeModelId) }, detail: this.activeModelId }
                    : this.activeModelInstalled()
                    ? { id: 'model', status: 'ok', detail_code: 'model_running', detail_values: { model: String(MODELS[this.activeModelId]?.name ?? this.activeModelId) }, detail: this.activeModelId }
                    : { id: 'model', status: 'attention', detail_code: 'model_missing', detail_values: { model: String(MODELS[this.activeModelId]?.name ?? this.activeModelId) }, detail: this.activeModelId },
                { id: 'quality', status: 'optional', detail_code: s.media_cache_high_quality_event_snapshots ? 'quality_best' : 'quality_standard' },
                integrationsSection
            ]
        };
    }

    private matrix(): Json {
        const latency: Record<string, number> = { intel_npu: 41.6, intel_gpu: 63.2, intel_cpu: 180.4 };
        const providers: Json = { cpu: { compiles: true, ok: true, baseline: true, images_evaluated: 24 } };
        for (const provider of ['intel_cpu', 'intel_gpu', 'intel_npu']) {
            const failed = this.evalFailedProviders.includes(provider);
            providers[provider] = failed
                ? { compiles: false, ok: false, error: 'compile failed' }
                : { compiles: true, ok: true, finite: true, matches_cpu: true, images_compared: 24, latency_ms: latency[provider] };
        }
        const passed = PROVIDER_ORDER.filter((p) => !this.evalFailedProviders.includes(p));
        return {
            run_id: RUN_ID, generated_at: '2026-10-10T12:05:00Z', providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
            devices: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'], image_count: 24,
            models: { [this.evalModelId]: { baseline_provider: 'cpu', best_provider: passed[0], providers } }
        };
    }

    async handle(route: Route): Promise<void> {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;
        const method = request.method();
        let body: Json | null = null;
        try {
            body = request.postDataJSON() as Json | null;
        } catch {
            body = null;
        }
        this.requests.push({ method, path, body });
        const json = (payload: unknown, status = 200) => route.fulfill({ status, json: payload });

        if (path === '/api/auth/status') {
            return json({
                auth_required: this.authEnabled, public_access_enabled: false, is_authenticated: true,
                needs_initial_setup: this.needsInitialSetup, username: 'admin'
            });
        }
        if (path === '/api/auth/initial-setup' && method === 'POST') {
            this.needsInitialSetup = false;
            this.authEnabled = Boolean(body?.enable_auth);
            return json({ status: 'ok', access_token: this.authEnabled ? 'fixture-owner-session' : null, expires_in_hours: 24 });
        }
        if (path === '/api/auth/session-cookie') return json({ status: 'ok' });
        if (path === '/api/setup/state') return json(this.setupState());
        if (path === '/api/settings' && method === 'GET') return json(this.settings);
        if (path === '/api/settings' && method === 'POST') {
            if (this.settingsError) return json({ detail: this.settingsError }, 500);
            this.settings = { ...this.settings, ...(body ?? {}) };
            return json({ status: 'success' });
        }
        if (path === '/api/frigate/test') return this.frigateTestFails ? json({ detail: 'Frigate authentication failed.' }, 401) : json({ status: 'ok', version: '0.16.0' });
        if (path === '/api/settings/mqtt/test-publish') {
            return this.mqttFailure
                ? json({ status: 'error', cause: this.mqttFailure, service: 'mqtt', address: 'mqtt.invalid:1883', message: 'English fallback sentence.' }, 502)
                : json({ status: 'ok', message: 'Test message published' });
        }
        if (path === '/api/audio/sources') return json([]);
        if (path === '/api/frigate/config' && this.frigateConfigHeld) {
            await this.frigateConfigHeld;
            return route.abort().catch(() => undefined);
        }
        if (path === '/api/frigate/config') return this.frigateConfigFails ? json({ detail: 'unreachable' }, 502) : json({ cameras: { feeder: {}, nestbox: {} } });
        if (path === '/api/location/reverse-geocode') {
            if (this.reverseGeocodeDelayMs > 0) {
                await new Promise((resolve) => setTimeout(resolve, this.reverseGeocodeDelayMs));
            }
            return this.reverseGeocodeFails ? json({ detail: 'offline' }, 502) : json(this.reverseGeocodeResult);
        }
        if (path === '/api/backfill/status') return json(null);
        if (path === '/api/backfill/async' && method === 'POST') return json({ id: 'history-job', status: 'running', processed: 0, total: 20, message: 'Scanning Frigate event history' });
        if (path.startsWith('/api/frigate/camera/')) return route.fulfill({ status: 404, body: '' });
        if (path === '/api/classifier/status') return json(this.status());
        if (path === '/api/models/activity') return json({ activity: this.activity });
        if (path === '/api/models/available') return json([MODELS[MOBILENET], MODELS[DINO], MODELS[BROKEN], MODELS.small_birds]);
        if (path === '/api/models/families/resolved') return json({ small_birds: { effective_region: this.settings.bird_model_region_override === 'eu' ? 'eu' : 'na' } });
        if (path === '/api/models/installed') return json(this.installedResponse());

        const download = path.match(/^\/api\/models\/([^/]+)\/download$/);
        if (download && method === 'POST') return json({ status: 'pending', message: 'Download started' });
        const downloadStatus = path.match(/^\/api\/models\/download-status\/([^/]+)$/);
        if (downloadStatus) {
            const id = decodeURIComponent(downloadStatus[1]);
            if (this.downloadError) return json({ model_id: id, status: 'error', error: this.downloadError, progress: 0 });
            if (!this.downloadDone) return json({ model_id: id, status: 'downloading', progress: 48 });
            const existing = this.installed.find((m) => m.id === id);
            if (existing) {
                existing.ready = true;
                existing.reason = 'ready';
            } else {
                this.installed.push({
                    id, ready: true, reason: 'ready', validated: false,
                    validated_inference_providers: [], provider_preference_order: [], preferred_inference_provider: null
                });
            }
            return json({ model_id: id, status: 'completed', progress: 100 });
        }
        const activate = path.match(/^\/api\/models\/([^/]+)\/activate$/);
        if (activate && method === 'POST') {
            const target = this.installed.find((m) => m.id === activate[1]);
            if (!target) return json({ detail: 'Model not installed' }, 404);
            if (!target.validated) {
                return json({ detail: 'This model has not been validated on your hardware yet. Run validation before selecting it.' }, 409);
            }
            if (this.activationError) return json({ detail: this.activationError }, 500);
            this.activeModelId = target.id;
            this.settings = { ...this.settings, inference_provider: target.preferred_inference_provider ?? 'auto' };
            return json({ status: 'success', message: `Model ${target.id} activated` });
        }

        if (path === '/api/diagnostics/model-eval/runs' && method === 'POST') {
            this.evalState = 'running';
            this.evalModelId = ((body?.model_ids as string[]) ?? [])[0] ?? '';
            return json({ run_id: RUN_ID });
        }
        if (path === '/api/diagnostics/model-eval/runs') {
            return json({
                active: this.evalState === 'running'
                    ? { run_id: RUN_ID, phase: 'device_sweep', started_at: '2026-10-10T12:00:00Z', progress: { done: 2, total: 5, label: 'Checking Intel GPU' } }
                    : null,
                runs: []
            });
        }
        if (path === `/api/diagnostics/model-eval/runs/${RUN_ID}`) {
            if (this.evalState === 'running') return json({ run_id: RUN_ID, finished_at: null });
            if (this.evalState === 'error') return json({ run_id: RUN_ID, finished_at: null, error_code: this.evalError });
            const passed = PROVIDER_ORDER.filter((p) => !this.evalFailedProviders.includes(p));
            return json({
                run_id: RUN_ID, finished_at: '2026-10-10T12:05:00Z',
                models: [{
                    model_id: this.evalModelId, ready: true, active_provider: 'cpu', requested_provider: 'validation_sweep',
                    validated_providers: [...passed].reverse(), failed_providers: this.evalFailedProviders,
                    images_evaluated: 24, top1_accuracy: 0, top3_accuracy: 0, top5_accuracy: 0, abstention_rate: 0,
                    high_confidence_unknown_rate: 0, mean_latency_ms: 999, p50_latency_ms: 999, p95_latency_ms: 999,
                    shared_core_top1: 0, regional_top1: 0, warnings: this.evalWarnings
                }]
            });
        }
        if (path === `/api/diagnostics/model-eval/runs/${RUN_ID}/device_matrix.json`) return json(this.matrix());

        if (this.allowExtraReads && method === 'GET') return json({});
        this.unexpected.push(`${method} ${path}`);
        return json({ detail: 'Not found' }, 404);
    }
}

async function openFixture(page: Page, fake: FakeBackend, settings = false): Promise<string[]> {
    fake.allowExtraReads = settings;
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname === '/health' || url.pathname.startsWith('/api/'), (route) => fake.handle(route));
    await page.goto(`/browser-tests/setup-wizard.html${settings ? '?settings=1' : ''}`);
    return errors;
}

function wizard(page: Page) {
    return page.getByRole('dialog', { name: 'Setup wizard' });
}

async function expectStep(page: Page, title: string): Promise<void> {
    await expect(wizard(page).getByRole('heading', { level: 2, name: title, exact: true })).toBeVisible();
}

async function openSectionFromReview(page: Page, sectionTitle: string): Promise<void> {
    await expectStep(page, 'Review setup');
    const row = wizard(page).getByRole('listitem').filter({ hasText: sectionTitle });
    await row.getByRole('button', { name: 'Review', exact: true }).click();
}

async function openRerun(page: Page, fake: FakeBackend): Promise<string[]> {
    const errors = await openFixture(page, fake);
    await page.getByRole('button', { name: 'Open setup wizard' }).click();
    await expectStep(page, 'Review setup');
    return errors;
}

const continueButton = (page: Page) => wizard(page).getByRole('button', { name: 'Continue', exact: true });
const modelSelect = (page: Page) => wizard(page).getByLabel('Model', { exact: true });
const providerSelect = (page: Page) => wizard(page).getByLabel('Identification model runs on', { exact: true });
const latitude = (page: Page) => wizard(page).getByLabel('Latitude', { exact: true });
const longitude = (page: Page) => wizard(page).getByLabel('Longitude', { exact: true });
const validateButton = (page: Page) => wizard(page).getByRole('button', { name: 'Check it runs on this machine' });

for (const importHistory of [false, true]) {
test(`first run walks every step to Finish with history import ${importHistory} and isolated settings saves`, async ({ page }) => {
    test.setTimeout(60_000);
    const fake = new FakeBackend({ firstRun: true });
    const errors = await openFixture(page, fake);

    await expectStep(page, 'Set up YA-WAMF');
    await wizard(page).getByRole('button', { name: 'Get started' }).click();

    await expectStep(page, 'Owner account');
    await wizard(page).getByLabel('Password', { exact: true }).fill('feeder2026');
    await wizard(page).getByLabel('Confirm password').fill('feeder2026');
    await continueButton(page).click();

    await expectStep(page, 'Frigate & MQTT connection');
    expect(fake.posts('/api/auth/initial-setup')).toEqual([{ username: 'admin', password: 'feeder2026', enable_auth: true }]);
    await expect(continueButton(page)).toBeDisabled();
    await wizard(page).getByLabel('Frigate URL', { exact: true }).fill('http://frigate:5000');
    await wizard(page).getByLabel('MQTT broker').fill('mqtt');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    await expect(wizard(page).getByText('Connected to Frigate 0.16.0')).toBeVisible();
    await continueButton(page).click();

    await expectStep(page, 'Cameras');
    await wizard(page).getByRole('checkbox', { name: 'feeder', exact: true }).check();
    await wizard(page).getByRole('checkbox', { name: 'nestbox', exact: true }).check();
    await continueButton(page).click();

    await expectStep(page, 'Location and units');
    await wizard(page).getByText('Manual coordinates', { exact: true }).click();
    await latitude(page).fill(LAT);
    await longitude(page).fill(LON);
    await expect(wizard(page).locator('[data-setup-location-status]')).toContainText('Oregon, United States');
    await continueButton(page).click();

    await expectStep(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await expect(wizard(page).getByText('Download this model first. Then check that it runs on this machine.')).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await expect(wizard(page).locator('[data-setup-model-location-status]')).toContainText('Oregon, United States');

    await wizard(page).getByRole('button', { name: 'Download model' }).click();
    await expect(wizard(page).getByRole('progressbar', { name: 'Download model' })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    fake.downloadDone = true;
    await expect(wizard(page).getByText('Downloaded and verified.')).toBeVisible({ timeout: 10_000 });
    await expect(wizard(page).getByText('Check that this model runs on this machine before continuing.')).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();

    await validateButton(page).click();
    await expect(wizard(page).getByRole('progressbar', { name: 'Check it runs on this machine' })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await expect(modelSelect(page)).toBeDisabled();
    await expect(wizard(page).getByText('Leaving this step does not stop the check.', { exact: false })).toBeVisible();

    await expect.poll(() => fake.evalState).toBe('running');
    // The coordinates were already saved on the Location step before the check starts.
    const locationWrite = fake.requestIndex((r) => r.path === '/api/settings' && r.method === 'POST' && r.body?.location_latitude !== undefined);
    const runStart = fake.requestIndex((r) => r.path === '/api/diagnostics/model-eval/runs' && r.method === 'POST');
    expect(locationWrite).toBeGreaterThanOrEqual(0);
    expect(locationWrite).toBeLessThan(runStart);
    expect(fake.requests[locationWrite].body).toEqual({
        location_automatic: false,
        location_weather_unit_system: 'metric',
        location_latitude: 12.5,
        location_longitude: -45.25,
        location_state: 'Oregon',
        location_country: 'United States'
    });
    expect(fake.requests[runStart].body).toMatchObject({ sweep_devices: true, compat_only: true, model_ids: [DINO] });

    fake.finishEval();
    await expect(wizard(page).getByText('Best device that passed: Intel NPU (OpenVINO), 42\u00a0ms a photo')).toBeVisible({ timeout: 10_000 });
    await expect(wizard(page).getByText('It did not measure accuracy', { exact: false })).toBeVisible();
    await expect(wizard(page).getByText('999')).toHaveCount(0);
    await expect(providerSelect(page)).toHaveValue('intel_npu');
    await expect(continueButton(page)).toBeEnabled();
    await continueButton(page).click();

    await expectStep(page, 'Best available snapshots');
    expect(fake.posts(`/api/models/${DINO}/activate`)).toHaveLength(1);
    expect(fake.activeModelId).toBe(DINO);
    expect(fake.settings.inference_provider).toBe('intel_npu');
    expect(fake.settings.location_automatic).toBe(false);
    expect(fake.settings.location_latitude).toBe(12.5);
    expect(fake.settings.location_longitude).toBe(-45.25);
    expect(fake.settings.location_country).toBe('United States');
    await continueButton(page).click();

    await expectStep(page, 'Integrations');
    await continueButton(page).click();
    // The two optional closing questions share one screen.
    await expectStep(page, 'Optional extras');
    await expect(wizard(page).getByRole('checkbox', { name: /share anonymous usage stats/i })).not.toBeChecked();
    await expect(wizard(page).getByRole('checkbox', { name: /health/i })).not.toBeChecked();
    if (importHistory) {
        await wizard(page).getByRole('checkbox', { name: 'Import the bird events Frigate still keeps' }).check();
        await wizard(page).getByText('Last week', { exact: true }).click();
        await wizard(page).getByRole('button', { name: 'Import & continue' }).click();
    } else {
        await continueButton(page).click();
    }

    await expectStep(page, 'Review setup');
    await expect(wizard(page).getByRole('listitem').filter({ hasText: 'Location and units' })).toContainText('Oregon, United States');
    await expect(wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' })).toContainText('DINOv2 B/14 with location');
    await wizard(page).getByRole('button', { name: 'Finish' }).click();
    await expect(page.getByRole('heading', { name: 'App opened' })).toBeVisible();
    await expect(wizard(page)).toHaveCount(0);

    expect(fake.settingsWrites()).toEqual([
        { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: false, mqtt_username: '' },
        { cameras: ['feeder', 'nestbox'] },
        {
            location_automatic: false,
            location_weather_unit_system: 'metric',
            location_latitude: 12.5,
            location_longitude: -45.25,
            location_state: 'Oregon',
            location_country: 'United States'
        },
        { inference_provider: 'intel_npu' },
        { media_cache_high_quality_event_snapshots: true },
        { birdnet_enabled: false, birdnet_url: '', ha_weather_enabled: false, ebird_enabled: false, inaturalist_enabled: false, birdweather_enabled: false, llm_enabled: false },
        { telemetry_enabled: false, telemetry_health_enabled: false }
    ]);
    expect(fake.settings.classification_threshold).toBe(0.6);
    expect(fake.settings.birdweather_station_token).toBe('***REDACTED***');
    expect(fake.requests.some((r) => r.path.endsWith('/cancel'))).toBe(false);
    expect(fake.posts('/api/backfill/async')).toEqual(importHistory ? [{ date_range: 'week' }] : []);
    expect(fake.unexpected).toEqual([]);
    expect(errors).toEqual([]);
});
}

test('a re-run edits one section and leaves every other setting alone', async ({ page }) => {
    const fake = new FakeBackend({ settings: { location_latitude: 10, location_longitude: 20, frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', cameras: ['feeder'] } });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await expectStep(page, 'Model and hardware');
    await expect(modelSelect(page)).toHaveValue(MOBILENET);
    // Location note is offered only for a model that reads it.
    await expect(wizard(page).locator('[data-setup-model-location-note]')).toHaveCount(0);
    await expect(providerSelect(page)).toHaveValue('auto');
    await providerSelect(page).selectOption('cpu');
    await continueButton(page).click();

    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{ inference_provider: 'cpu' }]);
    expect(fake.posts(`/api/models/${MOBILENET}/activate`)).toEqual([]);

    await openSectionFromReview(page, 'Cameras');
    await expect(wizard(page).getByRole('checkbox', { name: 'feeder', exact: true })).toBeChecked();
    await wizard(page).getByRole('button', { name: 'Back' }).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{ inference_provider: 'cpu' }]);

    await wizard(page).getByRole('button', { name: 'Done' }).click();
    await expect(wizard(page)).toHaveCount(0);
    expect(fake.settings).toMatchObject({ location_latitude: 10, location_longitude: 20, classification_threshold: 0.6, cameras: ['feeder'] });
    expect(fake.unexpected).toEqual([]);
    expect(errors).toEqual([]);
});

test('location step validates manual coordinates, persists automatic=false and geocoded region, and degrades gracefully offline', async ({ page }) => {
    const fake = new FakeBackend({
        settings: { location_automatic: false, location_latitude: 10, location_longitude: 20, location_weather_unit_system: 'metric' }
    });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Location and units');
    await expectStep(page, 'Location and units');
    await expect(latitude(page)).toHaveValue('10');
    await expect(longitude(page)).toHaveValue('20');

    await latitude(page).fill('');
    await expect(wizard(page).getByRole('alert').filter({ hasText: 'Enter both latitude and longitude, or switch to Auto-detect.' })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();

    await latitude(page).fill('91');
    await expect(wizard(page).getByRole('alert').filter({ hasText: 'Latitude must be −90 to 90 and longitude −180 to 180.' })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await longitude(page).fill('-181');
    await latitude(page).fill('45');
    await expect(wizard(page).getByRole('alert').filter({ hasText: 'Latitude must be −90 to 90 and longitude −180 to 180.' })).toBeVisible();

    await latitude(page).fill('0');
    await longitude(page).fill('0');
    await expect(wizard(page).getByRole('alert')).toHaveCount(0);
    await wizard(page).getByLabel('Display units').selectOption('imperial');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{
        location_automatic: false,
        location_weather_unit_system: 'imperial',
        location_latitude: 0,
        location_longitude: 0,
        location_state: 'Oregon',
        location_country: 'United States'
    }]);

    // Moving from Oregon, United States to a state-less country clears prior state while saving
    // the new country, and clicking Continue while a lookup is still in flight never leaks Oregon.
    fake.reverseGeocodeFails = false;
    fake.reverseGeocodeResult = { state: null, country: 'Singapore', place_guess: 'Singapore' };
    fake.reverseGeocodeDelayMs = 150;
    await openSectionFromReview(page, 'Location and units');
    await latitude(page).fill('1.35');
    await longitude(page).fill('103.82');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites().at(-1)).toEqual({
        location_automatic: false,
        location_weather_unit_system: 'imperial',
        location_latitude: 1.35,
        location_longitude: 103.82,
        location_state: null,
        location_country: 'Singapore'
    });
    fake.reverseGeocodeDelayMs = 0;

    // Refining extra decimal places within the same 2-decimal coordKey must not wedge Looking up...
    fake.reverseGeocodeResult = { state: 'England', country: 'United Kingdom', place_guess: 'England, United Kingdom' };
    await openSectionFromReview(page, 'Location and units');
    await latitude(page).fill('51.507');
    await longitude(page).fill('-0.127');
    await latitude(page).fill('51.5074');
    await expect(wizard(page).locator('[data-setup-location-status]')).toContainText('England, United Kingdom');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites().at(-1)).toEqual({
        location_automatic: false,
        location_weather_unit_system: 'imperial',
        location_latitude: 51.5074,
        location_longitude: -0.127,
        location_state: 'England',
        location_country: 'United Kingdom'
    });

    // Offline reverse-geocoding failure must not block saving manual coordinates and clears stale region metadata.
    fake.reverseGeocodeFails = true;
    await openSectionFromReview(page, 'Location and units');
    await latitude(page).fill(LAT);
    await longitude(page).fill(LON);
    await expect(wizard(page).locator('[data-setup-location-status]')).toContainText('Your coordinates will still be saved.');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites().at(-1)).toEqual({
        location_automatic: false,
        location_weather_unit_system: 'imperial',
        location_latitude: 12.5,
        location_longitude: -45.25,
        location_state: null,
        location_country: null
    });

    // Switching back to Auto-detect saves location_automatic: true.
    await openSectionFromReview(page, 'Location and units');
    await wizard(page).getByText('Auto-detect', { exact: true }).click();
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites().at(-1)).toEqual({
        location_automatic: true,
        location_weather_unit_system: 'imperial'
    });
    expect(errors).toEqual([]);
});

test('a failed check is said in words and keeps Continue disabled', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated: false, validated_inference_providers: [], provider_preference_order: [], preferred_inference_provider: null }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await expect(wizard(page).locator('[data-setup-model-location-status]')).toContainText('No coordinates are saved yet');
    await expect(wizard(page).getByRole('button', { name: 'Set feeder location' })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await validateButton(page).click();
    await expect(wizard(page).getByText('Continue is available when the check finishes.', { exact: false })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    // Nothing to save: no location was entered and none was saved.
    expect(fake.settingsWrites()).toEqual([]);

    // The server answers with a code. What it raised is in its log, not on the screen.
    fake.failEval('models_not_ready');
    await expect(wizard(page).getByRole('alert').filter({ hasText: 'A model chosen for this check is not installed and ready. Look at it in Settings → Identifying birds, then start again.' })).toBeVisible({ timeout: 10_000 });
    await expect(continueButton(page)).toBeDisabled();
    await expect(validateButton(page)).toBeEnabled();
    expect(fake.posts(`/api/models/${DINO}/activate`)).toEqual([]);
    expect(errors).toEqual([]);
});

test('an explicit provider choice survives the check when it passes', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated_inference_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'], provider_preference_order: PROVIDER_ORDER, preferred_inference_provider: 'intel_npu' }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    // Activation saves the model's recommendation, so the form shows it rather than an Auto it would not keep.
    await expect(providerSelect(page)).toHaveValue('intel_npu');
    await providerSelect(page).selectOption('intel_gpu');
    await validateButton(page).click();
    fake.finishEval();
    await expect(wizard(page).getByText('Best device that passed: Intel NPU (OpenVINO), 42 ms a photo')).toBeVisible({ timeout: 10_000 });
    await expect(providerSelect(page)).toHaveValue('intel_gpu');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.activeModelId).toBe(DINO);
    expect(fake.settings.inference_provider).toBe('intel_gpu');
    expect(fake.settingsWrites()).toEqual([{ inference_provider: 'intel_gpu' }]);
    expect(errors).toEqual([]);
});

test('an explicit provider that fails the check is replaced and the change is explained', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated_inference_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'], provider_preference_order: PROVIDER_ORDER, preferred_inference_provider: 'intel_npu' }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await providerSelect(page).selectOption('intel_npu');
    await validateButton(page).click();
    fake.finishEval(['intel_npu']);
    await expect(wizard(page).getByText('Intel NPU (OpenVINO) did not pass the check for this model, so Intel GPU (OpenVINO) is selected instead.')).toBeVisible({ timeout: 10_000 });
    await expect(wizard(page).getByText('Did not pass: Intel NPU (OpenVINO)')).toBeVisible();
    await expect(providerSelect(page)).toHaveValue('intel_gpu');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settings.inference_provider).toBe('intel_gpu');
    expect(errors).toEqual([]);
});

test('a failed activation stays on the model step and can be retried', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated_inference_providers: ['cpu', 'intel_npu'], provider_preference_order: ['intel_npu', 'cpu'], preferred_inference_provider: 'intel_npu' }] });
    fake.activationError = 'The model files are locked by another process.';
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await continueButton(page).click();
    await expect(wizard(page).getByRole('alert').filter({ hasText: 'The model files are locked by another process.' })).toBeVisible();
    await expectStep(page, 'Model and hardware');
    expect(fake.activeModelId).toBe(MOBILENET);
    // The provider is not written for a model that did not activate.
    expect(fake.settingsWrites()).toEqual([]);

    fake.activationError = null;
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.activeModelId).toBe(DINO);
    expect(fake.settingsWrites()).toEqual([
        { inference_provider: 'intel_npu' }
    ]);
    expect(errors).toEqual([]);
});

for (const leave of ['Back', 'Skip'] as const) {
    test(`a check still running after ${leave} cannot change the wizard or the saved settings`, async ({ page }) => {
        const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated: false, validated_inference_providers: [], provider_preference_order: [], preferred_inference_provider: null }] });
        const errors = await openRerun(page, fake);
        await openSectionFromReview(page, 'Model and hardware');
        await modelSelect(page).selectOption(DINO);
        await validateButton(page).click();
        await expect(wizard(page).getByRole('progressbar', { name: 'Check it runs on this machine' })).toBeVisible();
        await wizard(page).getByRole('button', { name: leave === 'Skip' ? 'Skip step' : leave, exact: true }).click();
        await expectStep(page, 'Review setup');

        const requestsAtLeave = fake.requests.length;
        fake.finishEval();
        await page.waitForTimeout(4_500);
        const later = fake.requests.slice(requestsAtLeave);
        expect(later.filter((r) => r.path.startsWith('/api/diagnostics/model-eval'))).toEqual([]);
        expect(later.filter((r) => r.method === 'POST')).toEqual([]);
        expect(fake.requests.some((r) => r.path.endsWith('/cancel'))).toBe(false);
        await expectStep(page, 'Review setup');

        // Coming back reads the finished check from the server.
        await openSectionFromReview(page, 'Model and hardware');
        await modelSelect(page).selectOption(DINO);
        await expect(continueButton(page)).toBeEnabled();
        expect(errors).toEqual([]);
    });
}

test('an incomplete install cannot be continued with and offers a fresh download', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: BROKEN, ready: false, reason: 'missing_labels', validated: true }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(BROKEN);
    await expect(wizard(page).getByText('This model install is incomplete.', { exact: false })).toBeVisible();
    await expect(continueButton(page)).toBeDisabled();
    await expect(wizard(page).getByRole('button', { name: 'Download model' })).toBeVisible();
    expect(errors).toEqual([]);
});

test('an explicit Auto choice is saved instead of the activation recommendation', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated_inference_providers: ['cpu', 'intel_npu'], provider_preference_order: ['intel_npu', 'cpu'], preferred_inference_provider: 'intel_npu' }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await providerSelect(page).selectOption('auto');
    await validateButton(page).click();
    fake.finishEval();
    await expect(wizard(page).getByText('Best device that passed: Intel NPU (OpenVINO), 42 ms a photo')).toBeVisible({ timeout: 10_000 });
    await expect(providerSelect(page)).toHaveValue('auto');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settings.inference_provider).toBe('auto');
    expect(fake.settingsWrites()).toEqual([{ inference_provider: 'auto' }]);
    expect(errors).toEqual([]);
});

test('a failed location save stays on the location step and keeps entered coordinates for retry', async ({ page }) => {
    const fake = new FakeBackend({});
    fake.settingsError = 'The configuration volume is read-only.';
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Location and units');
    await wizard(page).getByText('Manual coordinates', { exact: true }).click();
    await latitude(page).fill(LAT);
    await longitude(page).fill(LON);
    await continueButton(page).click();
    await expect(wizard(page).getByRole('alert').filter({ hasText: fake.settingsError })).toBeVisible();
    expect(fake.settings.location_latitude).toBeNull();
    await expect(latitude(page)).toHaveValue(LAT);
    await expect(longitude(page)).toHaveValue(LON);
    fake.settingsError = null;
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settings.location_automatic).toBe(false);
    expect(fake.settings.location_latitude).toBe(12.5);
    expect(fake.settings.location_longitude).toBe(-45.25);
    expect(errors).toEqual([]);
});

test('a failed download stays on the model step and can be retried', async ({ page }) => {
    const fake = new FakeBackend();
    fake.downloadError = 'Model checksum verification failed.';
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await wizard(page).getByRole('button', { name: 'Download model' }).click();
    await expect(wizard(page).getByRole('alert').filter({ hasText: fake.downloadError })).toBeVisible({ timeout: 10_000 });
    await expect(continueButton(page)).toBeDisabled();
    expect(fake.posts(`/api/models/${DINO}/activate`)).toEqual([]);
    fake.downloadError = null;
    fake.downloadDone = true;
    await wizard(page).getByRole('button', { name: 'Download model' }).click();
    await expect(wizard(page).getByText('Downloaded and verified.')).toBeVisible({ timeout: 10_000 });
    await expect(continueButton(page)).toBeDisabled();
    expect(fake.posts(`/api/models/${DINO}/download`)).toHaveLength(2);
    expect(errors).toEqual([]);
});

test('a validation response already in flight cannot refresh a step after Back', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: MOBILENET }, { id: DINO, validated: false }] });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    const held: { route?: Route } = {};
    await page.route(`**/api/diagnostics/model-eval/runs/${RUN_ID}`, route => { held.route = route; });
    await validateButton(page).click();
    await expect.poll(() => fake.evalState).toBe('running');
    fake.finishEval();
    await expect.poll(() => Boolean(held.route)).toBe(true);
    await wizard(page).getByRole('button', { name: 'Back', exact: true }).click();
    await expectStep(page, 'Review setup');
    // The review reads the classifier once for its own model row; what follows is the late response.
    await expect(wizard(page).locator('[data-setup-readiness]')).toHaveAttribute('data-setup-readiness', 'running');
    const atLeave = fake.requests.length;
    if (!held.route) throw new Error('Validation response was not held');
    await held.route.fulfill({ json: { run_id: RUN_ID, finished_at: '2026-10-10T12:05:00Z', models: [] } });
    // Flush the resolved fetch and its continuations before checking for forbidden follow-up reads.
    await page.waitForTimeout(200);
    const later = fake.requests.slice(atLeave);
    expect(later.filter(r => r.path === '/api/models/installed' || r.path === '/api/classifier/status' || r.path.includes('device_matrix') || r.method === 'POST')).toEqual([]);
    await expectStep(page, 'Review setup');
    expect(errors).toEqual([]);
});

test('connection re-run preserves a saved MQTT password without posting its redaction', async ({ page }) => {
    const fake = new FakeBackend({ settings: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_auth: true, mqtt_username: 'feeder-reader', mqtt_password: '***REDACTED***' } });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Frigate & MQTT connection');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    await expect(wizard(page).getByText('Test message published', { exact: true })).toBeVisible();
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{ frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: true, mqtt_username: 'feeder-reader' }]);
    expect(fake.settings.mqtt_password).toBe('***REDACTED***');
    expect(fake.posts('/api/settings/mqtt/test-publish')).toEqual([{ server: 'mqtt', port: 1883, auth: true, username: 'feeder-reader', password: '' }]);
    expect(errors).toEqual([]);
});

for (const change of ['location', 'cameras', 'quality', 'integrations'] as const) {
    test(`wizard ${change} saves survive a later Settings save without losing unrelated edits`, async ({ page }) => {
        const fake = new FakeBackend({
            activeModelId: DINO,
            installed: [{ id: DINO, validated_inference_providers: ['cpu', 'intel_npu'], provider_preference_order: ['intel_npu', 'cpu'], preferred_inference_provider: 'intel_npu' }],
            settings: { inference_provider: 'intel_npu', location_latitude: 10, location_longitude: 20 }
        });
        // Settings reads some other panels during mount; this test exercises the real
        // model/location/cameras forms and intercepts those unrelated reads as empty.
        const errors = await openFixture(page, fake, true);
        const slider = page.locator('#confidence-threshold-slider');
        await expect(slider, JSON.stringify(errors)).toHaveValue('0.6');
        await slider.fill('0.75');
        await page.locator('[data-setup-wizard-action]:visible').click();
        if (change === 'location') {
            await openSectionFromReview(page, 'Location and units');
            await wizard(page).getByText('Manual coordinates', { exact: true }).click();
            await latitude(page).fill(LAT);
            await longitude(page).fill(LON);
        } else if (change === 'cameras') {
            await openSectionFromReview(page, 'Cameras');
            await wizard(page).getByRole('checkbox', { name: 'feeder', exact: true }).check();
            await wizard(page).getByRole('checkbox', { name: 'nestbox', exact: true }).check();
        } else if (change === 'quality') {
            await openSectionFromReview(page, 'Best available snapshots');
            await wizard(page).getByRole('checkbox', { name: 'Best available event snapshots' }).uncheck();
        } else {
            await openSectionFromReview(page, 'Integrations');
            await wizard(page).getByRole('checkbox', { name: /^eBird/ }).check();
        }
        await continueButton(page).click();
        await expectStep(page, 'Review setup');
        await wizard(page).getByRole('button', { name: 'Done', exact: true }).click();
        await expect(slider).toHaveValue('0.75');
        await page.getByRole('button', { name: 'Save changes', exact: true }).click();
        await expect.poll(() => fake.settingsWrites().length).toBeGreaterThan(1);
        const save = fake.settingsWrites().at(-1);
        expect(save).toEqual({ classification_threshold: 0.75 });
        if (change === 'location') expect(fake.settings).toMatchObject({ location_automatic: false, location_latitude: 12.5, location_longitude: -45.25, location_country: 'United States', location_state: 'Oregon' });
        if (change === 'cameras') expect(fake.settings.cameras).toEqual(['feeder', 'nestbox']);
        if (change === 'quality') expect(fake.settings.media_cache_high_quality_event_snapshots).toBe(false);
        if (change === 'integrations') expect(fake.settings.ebird_enabled).toBe(true);
        expect(errors).toEqual([]);
    });
}

test('in first run, a section opened from Review goes straight back to Review', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    await openFixture(page, fake);
    await expectStep(page, 'Set up YA-WAMF');
    await wizard(page).getByRole('button', { name: 'Get started' }).click();
    await wizard(page).getByRole('checkbox').check();
    await continueButton(page).click();
    await expectStep(page, 'Frigate & MQTT connection');
    await wizard(page).getByLabel('Frigate URL', { exact: true }).fill('http://frigate:5000');
    await wizard(page).getByLabel('MQTT broker').fill('mqtt');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    await expect(wizard(page).getByText('Connected to Frigate 0.16.0')).toBeVisible();
    await continueButton(page).click();
    await expectStep(page, 'Cameras');
    await continueButton(page).click();
    await expectStep(page, 'Location and units');
    await wizard(page).getByRole('button', { name: 'Skip step' }).click();
    await expectStep(page, 'Model and hardware');
    await wizard(page).getByRole('button', { name: 'Skip step' }).click();
    await wizard(page).getByRole('button', { name: 'Skip step' }).click();
    await wizard(page).getByRole('button', { name: 'Skip step' }).click();
    await expectStep(page, 'Optional extras');
    await continueButton(page).click();
    await openSectionFromReview(page, 'Best available snapshots');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    await wizard(page).getByRole('button', { name: 'Finish', exact: true }).click();
    await expect(wizard(page)).toHaveCount(0);
});

test('reloading part way through first run comes back to the same step, and Finish ends it', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    await openFixture(page, fake);
    await wizard(page).getByRole('button', { name: 'Get started' }).click();
    await wizard(page).getByRole('checkbox').check();
    await continueButton(page).click();
    await expectStep(page, 'Frigate & MQTT connection');

    await page.reload();

    await expectStep(page, 'Frigate & MQTT connection');
    await wizard(page).getByRole('button', { name: 'Skip setup' }).click();
    await wizard(page).getByRole('button', { name: 'Skip and open the app' }).click();
    await expect(wizard(page)).toHaveCount(0);

    await page.reload();

    await expect(page.getByRole('heading', { name: 'App opened' })).toBeVisible();
    await expect(wizard(page)).toHaveCount(0);
});

test('a failed Frigate test says how to give it a token', async ({ page }) => {
    const fake = new FakeBackend({});
    fake.frigateTestFails = true;
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Frigate & MQTT connection');
    await expect(wizard(page).locator('[data-setup-frigate-auth-hint]')).toHaveCount(0);
    await wizard(page).getByLabel('Frigate URL', { exact: true }).fill('http://frigate:5000');
    await wizard(page).getByLabel('MQTT broker').fill('mqtt');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    await expect(wizard(page).locator('[data-setup-frigate-auth-hint]')).toContainText('FRIGATE__FRIGATE_AUTH_TOKEN');
});

test('a failed check is not also reported as a green completion', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: DINO, ready: true, validated: false }] });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await validateButton(page).click();
    await expect(wizard(page).getByText('Checking this model on each device…').or(wizard(page).getByText('Starting the check…')).first()).toBeVisible();
    fake.evalWarnings = [{ severity: 'critical', code: 'failed', message: 'The model could not be loaded on this host.' }];
    fake.finishEval(['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu']);
    await expect(wizard(page).getByRole('alert')).toContainText('did not pass the check');
    await expect(wizard(page).locator('[data-setup-model-warning]')).toHaveText('The model could not be loaded on this host.');
    await expect(wizard(page).getByText('The check finished')).toHaveCount(0);
    await expect(wizard(page).getByText(/Runtime:|providers:/)).toHaveCount(0);
});

test('cameras come from Frigate, and a saved name it does not have is flagged', async ({ page }) => {
    const fake = new FakeBackend({ settings: { cameras: ['feedr'] } });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Cameras');
    const choices = wizard(page).locator('[data-setup-camera-choices]');
    await expect(choices.getByRole('checkbox')).toHaveCount(3);
    await expect(wizard(page).getByLabel('Cameras (comma-separated)')).toHaveCount(0);
    await expect(choices.locator('[data-setup-camera-missing]')).toHaveCount(1);
    await expect(choices.locator('[data-setup-camera-summary]')).toContainText('Watching 1 camera.');
    await choices.getByRole('checkbox', { name: /^feedr/ }).uncheck();
    await expect(choices.locator('[data-setup-camera-summary]')).toContainText('Watching every camera');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toContainEqual({ cameras: [] });
});

test('typing cameras is only offered when Frigate cannot be read, and says the names go unchecked', async ({ page }) => {
    const fake = new FakeBackend({});
    fake.frigateConfigFails = true;
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Cameras');
    await expect(wizard(page).locator('[data-setup-camera-unread]')).toContainText('could not be read');
    await wizard(page).getByLabel('Cameras (comma-separated)').fill('feeder, feeder, nestbox');
    fake.frigateConfigFails = false;
    await wizard(page).getByRole('button', { name: "Read Frigate's cameras again" }).click();
    const choices = wizard(page).locator('[data-setup-camera-choices]');
    await expect(choices.getByRole('checkbox', { name: 'nestbox', exact: true })).toBeChecked();
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toContainEqual({ cameras: ['feeder', 'nestbox'] });
});

test('a regional model says which species list it will use, and validating runs the region chosen', async ({ page }) => {
    const fake = new FakeBackend({ installed: [{ id: 'small_birds', ready: true, validated: false }] });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption('small_birds');
    const region = wizard(page).locator('[data-setup-model-region]');
    await expect(region.getByRole('status')).toContainText('No country is saved, so Auto uses the North American species list');
    await region.getByLabel('Bird model region').selectOption('eu');
    await expect(region.getByRole('status')).toContainText('This model will use the species list for Europe.');
    await expect.poll(() => fake.settingsWrites()).toContainEqual({ bird_model_region_override: 'eu' });
    await expect(wizard(page).getByText('Saved:', { exact: false })).toHaveCount(0);
    await validateButton(page).click();
    await expect.poll(() => fake.posts('/api/diagnostics/model-eval/runs').length).toBe(1);
    expect(fake.requestIndex(r => r.method === 'POST' && r.path === '/api/settings')).toBeLessThan(
        fake.requestIndex(r => r.method === 'POST' && r.path === '/api/diagnostics/model-eval/runs')
    );
});

test('a saved country names the species list, and a model that is not regional asks no region question', async ({ page }) => {
    const fake = new FakeBackend({
        activeModelId: MOBILENET,
        installed: [{ id: MOBILENET }, { id: 'small_birds', ready: true, validated: false }],
        settings: { location_country: 'France', bird_model_region_override: 'eu' }
    });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    // Only once the step has loaded does an absent control mean anything.
    await expect(modelSelect(page)).toHaveValue(MOBILENET);
    await expect(wizard(page).locator('[data-setup-model-region]')).toHaveCount(0);
    await modelSelect(page).selectOption('small_birds');
    await wizard(page).getByLabel('Bird model region').selectOption('auto');
    await expect(wizard(page).locator('[data-setup-model-region]').getByRole('status')).toContainText('Your saved country selects the species list');
});

test('the review names what it measured: no password is a choice, and a saved connection that fails is not ready', async ({ page }) => {
    const fake = new FakeBackend({ settings: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt' } });
    fake.connectionReading = 'unreachable';
    const errors = await openRerun(page, fake);
    const account = wizard(page).getByRole('listitem').filter({ hasText: 'Owner account' });
    await expect(account.locator('[data-setup-status]')).toHaveText('No password');
    await expect(account).toContainText('Authentication disabled');
    await expect(account).not.toContainText('Configured');
    const connection = wizard(page).getByRole('listitem').filter({ hasText: 'Frigate & MQTT connection' });
    await expect(connection.locator('[data-setup-status]')).toHaveText('Not reachable');
    await expect(connection).toContainText('Could not reach: MQTT broker, Frigate.');
    expect(errors).toEqual([]);
});

test('the review says connected only once the connection was measured working', async ({ page }) => {
    const fake = new FakeBackend({ settings: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt' } });
    fake.connectionReading = 'connected';
    await openRerun(page, fake);
    const connection = wizard(page).getByRole('listitem').filter({ hasText: 'Frigate & MQTT connection' });
    await expect(connection.locator('[data-setup-status]')).toHaveText('Connected');
});

test('first run opens on the step, not on the control that abandons setup', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    await openFixture(page, fake);
    await expectStep(page, 'Set up YA-WAMF');
    // Enter on arrival must never head for "Skip setup".
    await expect(wizard(page).getByRole('heading', { level: 2, name: 'Set up YA-WAMF' })).toBeFocused();
    await expect(wizard(page).locator('[data-setup-welcome-covers] li')).toHaveCount(4);
});

test('a disabled Continue says why, and an unreachable Frigate can be set up later', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    fake.frigateTestFails = true;
    const errors = await openFixture(page, fake);
    await wizard(page).getByRole('button', { name: 'Get started' }).click();
    await wizard(page).getByRole('checkbox').check();
    await continueButton(page).click();
    await expectStep(page, 'Frigate & MQTT connection');

    // Nothing saved yet: Continue is disabled, and the reason is on screen and tied to the button.
    await expect(continueButton(page)).toBeDisabled();
    const reason = wizard(page).locator('[data-setup-continue-blocked]');
    await expect(reason).toHaveText('Save and test the connection to continue, or choose “Set up later”.');
    await expect(continueButton(page)).toHaveAttribute('aria-describedby', 'setup-continue-blocked');
    // What waits on the connection is stated before the choice is made.
    await expect(wizard(page).locator('[data-setup-connection-later]')).toContainText('no visits arrive, no photos or clips can be fetched');

    // A failed test is a red row that states its outcome in a word, not a colour alone.
    await wizard(page).getByLabel('Frigate URL', { exact: true }).fill('http://frigate.invalid:5000');
    await wizard(page).getByLabel('MQTT broker').fill('mqtt.invalid');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    const failed = wizard(page).locator('[data-setup-connection-result="failed"]');
    await expect(failed).toContainText('Frigate API');
    await expect(failed).toContainText('Failed');
    await expect(wizard(page).getByRole('button', { name: 'Test again' })).toBeVisible();

    // The MQTT switch is the same control Settings uses.
    await expect(wizard(page).getByRole('switch', { name: 'MQTT authentication' })).toHaveAttribute('aria-checked', 'false');

    await wizard(page).getByRole('button', { name: 'Set up later' }).click();
    await expectStep(page, 'Cameras');
    expect(errors).toEqual([]);
});

test('the model step opens with a model selected even when the running model is not in the catalogue', async ({ page }) => {
    // The bundled fallback runs under an id no catalogue entry has, and nothing else is installed.
    const fake = new FakeBackend({ installed: [], activeModelId: 'model.tflite' });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await expect(modelSelect(page)).toHaveValue(MOBILENET);
    await expect(continueButton(page)).toBeDisabled();
    await expect(wizard(page).locator('[data-setup-continue-blocked]')).toContainText('Download this model to continue, or skip this step');
});

test('a failed broker test is worded from its cause code in the page language', async ({ page }) => {
    const fake = new FakeBackend({});
    fake.mqttFailure = 'host_not_found';
    await page.addInitScript(() => localStorage.setItem('preferred-language', 'de'));
    await openFixture(page, fake);
    await page.getByRole('button', { name: 'Open setup wizard' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('listitem').filter({ hasText: 'Frigate' }).first().getByRole('button').click();
    await dialog.locator('#setup-frigate-url').fill('http://frigate:5000');
    await dialog.locator('#setup-mqtt-server').fill('mqtt.invalid');
    await dialog.locator('#setup-mqtt-server').press('Tab');
    await dialog.getByRole('button', { name: /test/i }).click();
    const failed = dialog.locator('[data-setup-connection-result="failed"]');
    await expect(failed).toContainText('Der Hostname in mqtt.invalid:1883 wurde nicht gefunden. Prüfen Sie die Adresse.');
    await expect(failed).toContainText('MQTT-Broker');
    await expect(dialog).not.toContainText('English fallback sentence.');
});

test('the cameras step says it is waiting for Frigate, lets setup continue, and stops waiting after 8 seconds', async ({ page }, testInfo) => {
    // Real time: a held clock also holds the step's fade and the step bar's colours, which made
    // the captures look half drawn. The wait is 8 seconds, so the test allows for it.
    test.setTimeout(45_000);
    const fake = new FakeBackend({ settings: { cameras: ['feeder'] } });
    let release = (): void => {};
    fake.frigateConfigHeld = new Promise<void>((resolve) => { release = resolve; });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Cameras');
    await expectStep(page, 'Cameras');

    // The settings have loaded; what is still outstanding is Frigate, and the step says so.
    const waiting = wizard(page).locator('[data-setup-camera-reading]');
    await expect(waiting).toHaveText("Asking Frigate for its cameras, for up to 8 seconds. You can continue without waiting: the cameras already saved stay as they are.");
    await expect(wizard(page).getByText('Loading your saved settings…')).toHaveCount(0);
    await expect(continueButton(page)).toBeEnabled();
    await expect(wizard(page).locator('[data-setup-continue-blocked]')).toHaveCount(0);
    // The fade and the bar's colour change have ended once the step stops animating.
    await expect.poll(() => page.evaluate(() => document.getAnimations().filter((animation) => animation.playState === 'running' && !(animation.effect?.getComputedTiming().iterations === Infinity)).length)).toBe(0);
    await page.screenshot({ path: testInfo.outputPath('cameras-waiting-for-frigate.png') });

    await expect(wizard(page).locator('[data-setup-camera-unread]')).toContainText('Frigate did not answer within 8 seconds, so these names cannot be checked.', { timeout: 12_000 });
    await expect(waiting).toHaveCount(0);
    await expect(wizard(page).getByLabel('Cameras (comma-separated)')).toHaveValue('feeder');
    await page.screenshot({ path: testInfo.outputPath('cameras-frigate-timed-out.png') });
    release();
});

test('continuing while Frigate is still being asked keeps the saved cameras', async ({ page }) => {
    const fake = new FakeBackend({ settings: { cameras: ['feeder'] } });
    fake.frigateConfigHeld = new Promise<void>(() => {});
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Cameras');
    await expect(wizard(page).locator('[data-setup-camera-reading]')).toBeVisible();
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toContainEqual({ cameras: ['feeder'] });
});

for (const section of ['Model and hardware', 'Cameras']) {
    test(`${section}: Back and Continue stay inside the card at 1440x900 while the step scrolls`, async ({ page }, testInfo) => {
        await page.setViewportSize({ width: 1440, height: 900 });
        const fake = new FakeBackend({});
        await openRerun(page, fake);
        await openSectionFromReview(page, section);
        await expectStep(page, section);
        const action = section === 'Model and hardware' ? validateButton(page) : continueButton(page);
        const footer = wizard(page).locator('[data-setup-footer]');
        await expect(footer).toBeVisible();
        const inside = async (): Promise<boolean> => {
            const card = await wizard(page).boundingBox();
            const bar = await footer.boundingBox();
            if (!card || !bar) return false;
            return bar.y >= card.y && bar.y + bar.height <= card.y + card.height + 1 && card.y >= 0 && card.y + card.height <= 900;
        };
        await expect.poll(inside).toBe(true);
        // The footer is not part of what scrolls.
        const scroller = wizard(page).locator('[data-setup-scroll]');
        await scroller.evaluate((element) => { element.scrollTop = element.scrollHeight; });
        await expect.poll(inside).toBe(true);
        expect(await footer.evaluate((element) => element.closest('[data-setup-scroll]') === null)).toBe(true);
        await expect(action).toBeAttached();
        await expect.poll(() => page.evaluate(() => document.getAnimations().filter((animation) => animation.playState === 'running' && !(animation.effect?.getComputedTiming().iterations === Infinity)).length)).toBe(0);
        await page.screenshot({ path: testInfo.outputPath(`footer-pinned-${section.split(' ')[0].toLowerCase()}.png`) });
    });
}

test('the review and the model step read the same state for a model that is not on this install', async ({ page }, testInfo) => {
    const fake = new FakeBackend({ installed: [] });
    const errors = await openRerun(page, fake);
    const model = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' });
    await expect(model.locator('[data-setup-status]')).toHaveText('Needs a download');
    await expect(model).toContainText('MobileNet V2 birds is not on this install, so nothing is naming birds yet.');
    await expect(model).not.toContainText('Configured');
    await page.screenshot({ path: testInfo.outputPath('review-model-needs-download.png') });

    await model.getByRole('button', { name: 'Review', exact: true }).click();
    await expect(wizard(page).locator('[data-identification-status="missing"]')).toContainText('Nothing is naming birds yet');
    expect(errors).toEqual([]);
});

test('the review words a working model from its runtime report', async ({ page }) => {
    await openRerun(page, new FakeBackend({}));
    const model = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' });
    await expect(model.locator('[data-setup-status]')).toHaveText('Running');
    // The word comes from the classifier's own report, the one the model step reads.
    await expect(model.locator('[data-setup-status]')).toHaveAttribute('data-setup-readiness', 'running');
});

test('the review does not call a model ready when its files are here but it could not be loaded', async ({ page }, testInfo) => {
    const fake = new FakeBackend({});
    fake.modelFailedToLoad = true;
    await openRerun(page, fake);
    const model = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' });
    await expect(model.locator('[data-setup-status]')).toHaveText('Could not load');
    await expect(model).toContainText('MobileNet V2 birds is installed but could not be loaded, so nothing is naming birds.');
    await page.screenshot({ path: testInfo.outputPath('review-model-could-not-load.png') });
});

test('the step bar marks the steps done, the current one and those ahead differently', async ({ page }) => {
    await openRerun(page, new FakeBackend({ settings: { cameras: ['feeder'] } }));
    await openSectionFromReview(page, 'Cameras');
    await expectStep(page, 'Cameras');
    const segments = wizard(page).getByRole('list', { name: 'Setup steps' }).getByRole('listitem');
    await expect(segments).toHaveCount(10);
    await expect(segments.nth(3)).toHaveAttribute('aria-current', 'step');
    // Colours settle after a 300ms transition; read them once they stop changing.
    const colours = async (): Promise<string[]> => segments.evaluateAll((items) => items.map((item) => getComputedStyle(item).backgroundColor));
    await expect.poll(async () => new Set((await colours()).slice(4)).size).toBe(1);
    const drawn = await colours();
    // Step 4 of 10: three done, one current, six ahead. The ones ahead are not filled like the rest.
    expect(new Set(drawn.slice(0, 3)).size).toBe(1);
    expect(drawn[4]).not.toBe(drawn[3]);
    expect(drawn[4]).not.toBe(drawn[0]);
    expect(drawn[3]).not.toBe(drawn[0]);
});

test('the review says "Not reported" when the classifier answers with no evidence, not "Chosen" or an old "Running"', async ({ page }, testInfo) => {
    const fake = new FakeBackend({});
    // A report that names the model and says nothing of a worker, a plan or a load.
    fake.statusOverride = { runtime_source: null, loaded: null };
    await openRerun(page, fake);
    const status = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' }).locator('[data-setup-status]');
    await expect(status).toHaveText('Not reported');
    await expect(status).toHaveAttribute('data-setup-readiness', 'unknown');
    // Neutral: nothing was measured, so it is neither green nor a call to act.
    await expect(status).toHaveAttribute('data-setup-tone', 'optional');
    await page.screenshot({ path: testInfo.outputPath('review-model-not-reported.png') });
});

test('the review says a model that is still loading is loading', async ({ page }) => {
    const fake = new FakeBackend({});
    fake.statusOverride = { runtime_source: 'in_process', loaded: null };
    await openRerun(page, fake);
    const status = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' }).locator('[data-setup-status]');
    await expect(status).toHaveText('Loading');
    await expect(status).toHaveAttribute('data-setup-tone', 'optional');
});

test('the review shows a download the server reports, and reads the model again when it ends', async ({ page }) => {
    const fake = new FakeBackend({ installed: [] });
    fake.activity = { [MOBILENET]: 'downloading' };
    await openRerun(page, fake);
    const status = wizard(page).getByRole('listitem').filter({ hasText: 'Model and hardware' }).locator('[data-setup-status]');
    await expect(status).toHaveText('Downloading');
    await expect(status).toHaveAttribute('data-setup-tone', 'optional');
    // The download ends on the server; nobody presses anything on this page.
    fake.installed.push({ id: MOBILENET, ready: true, reason: 'ready', validated: true, validated_inference_providers: ['cpu'], provider_preference_order: ['cpu'], preferred_inference_provider: 'cpu' });
    fake.activity = {};
    await expect(status).toHaveText('Running', { timeout: 10_000 });
});

/**
 * A phone or small tablet held sideways: every action of the step on screen stays fully in view,
 * inside the window and the card, and the page never scrolls sideways (round-5 brief: 1024 × 600
 * and 844 × 390 landscape without hidden actions).
 */
async function expectActionsInView(page: Page, scope: string): Promise<void> {
    const viewport = page.viewportSize();
    if (!viewport) throw new Error('No viewport');
    const card = await wizard(page).boundingBox();
    expect(card, `${scope}: the card`).not.toBeNull();
    expect((card?.y ?? 0) + (card?.height ?? 0), `${scope}: the card ends inside the window`).toBeLessThanOrEqual(viewport.height + 1);
    const actions = wizard(page).locator('[data-setup-footer] button:visible, [role="alertdialog"] button:visible');
    expect(await actions.count(), `${scope}: there are actions`).toBeGreaterThan(0);
    for (const action of await actions.all()) {
        const box = await action.boundingBox();
        const name = (await action.textContent())?.trim();
        expect(box, `${scope}: ${name}`).not.toBeNull();
        expect(box && box.y >= 0 && box.y + box.height <= viewport.height + 1 && box.x >= 0 && box.x + box.width <= viewport.width + 1, `${scope}: "${name}" is fully in view`).toBe(true);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${scope}: no sideways scroll`).toBeLessThanOrEqual(0);
}

for (const size of [{ width: 1024, height: 600 }, { width: 844, height: 390 }]) {
    test(`at ${size.width} × ${size.height} every step keeps its actions in view, the skip prompt included`, async ({ page }) => {
        test.setTimeout(60_000);
        await page.setViewportSize(size);
        const fake = new FakeBackend({ firstRun: true });
        await openFixture(page, fake);
        await expectStep(page, 'Set up YA-WAMF');
        await expectActionsInView(page, 'welcome');
        await wizard(page).getByRole('button', { name: 'Get started' }).click();
        await expectStep(page, 'Owner account');
        await expectActionsInView(page, 'account');
        await wizard(page).getByLabel('Password', { exact: true }).fill('feeder2026');
        await wizard(page).getByLabel('Confirm password').fill('feeder2026');
        await continueButton(page).click();
        await expectStep(page, 'Frigate & MQTT connection');
        await expectActionsInView(page, 'connection');
        // The skip prompt adds itself above the step: its own buttons and the step's stay in view.
        await wizard(page).getByRole('button', { name: 'Skip setup' }).click();
        await expect(wizard(page).getByRole('alertdialog')).toBeVisible();
        await expectActionsInView(page, 'skip prompt');
    });

    test(`at ${size.width} × ${size.height} a re-run's Review and Model steps keep their actions in view`, async ({ page }) => {
        await page.setViewportSize(size);
        const fake = new FakeBackend({ settings: { location_latitude: 10, location_longitude: 20, frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', cameras: ['feeder'] } });
        await openRerun(page, fake);
        await expectActionsInView(page, 'review');
        await openSectionFromReview(page, 'Model and hardware');
        await expectStep(page, 'Model and hardware');
        await expectActionsInView(page, 'model');
    });
}

test('at 1024 × 600 the wizard tightens: the step heading sits near the top of the card, and the step icon gives way', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    await page.setViewportSize({ width: 1024, height: 600 });
    await openFixture(page, fake);
    await expectStep(page, 'Set up YA-WAMF');
    // The header, the step's padding and its icon tighten or give way, so the heading starts high in the card.
    const card = await wizard(page).boundingBox();
    const heading = await wizard(page).getByRole('heading', { level: 2, name: 'Set up YA-WAMF', exact: true }).boundingBox();
    expect(card && heading && heading.y - card.y).toBeLessThan(110);
    await expect(wizard(page).locator('[data-setup-step-icon]')).toBeHidden();
    // A screen with room shows the step's mark again.
    await page.setViewportSize({ width: 1024, height: 768 });
    await expect(wizard(page).locator('[data-setup-step-icon]')).toBeVisible();
});

test('at 844 × 390 with larger text a failed skip says so in view, above the buttons, outside the scrolling words', async ({ page }) => {
    await page.setViewportSize({ width: 844, height: 390 });
    const fake = new FakeBackend({ firstRun: true });
    await openFixture(page, fake);
    // A reader's larger text size: the prompt's words alone now fill its scrolling box.
    await page.addStyleTag({ content: ':root { font-size: 22px !important; }' });
    await page.route('**/api/auth/initial-setup', (route) => route.fulfill({ status: 503, json: { detail: 'Service unavailable' } }));
    await expectStep(page, 'Set up YA-WAMF');
    await wizard(page).getByRole('button', { name: 'Skip setup' }).click();
    const prompt = wizard(page).getByRole('alertdialog');
    await expect(prompt).toBeVisible();
    const skip = prompt.getByRole('button', { name: 'Skip and open the app' });
    await skip.click();
    const alert = prompt.getByRole('alert');
    await expect(alert).toHaveCount(1);
    await expect(skip).toBeEnabled();
    // The error is fully on screen, without scrolling anything, and above the button that was pressed.
    const viewport = page.viewportSize();
    const alertBox = await alert.boundingBox();
    const buttonBox = await skip.boundingBox();
    const promptBox = await prompt.boundingBox();
    expect(alertBox && viewport && alertBox.y >= 0 && alertBox.y + alertBox.height <= viewport.height, 'the error is in the window').toBe(true);
    expect(alertBox && promptBox && alertBox.y >= promptBox.y && alertBox.y + alertBox.height <= promptBox.y + promptBox.height, 'the error is inside the prompt').toBe(true);
    expect(alertBox && buttonBox && alertBox.y + alertBox.height <= buttonBox.y + 1, 'the error is above the buttons').toBe(true);
    // Not inside the scrolling words, which take a tab stop so the keyboard can scroll them anywhere.
    const words = prompt.locator('[data-skip-setup-text]');
    await expect(words).toHaveAttribute('tabindex', '0');
    expect(await words.locator('[role="alert"]').count()).toBe(0);
    // The wizard stays open on the step it was on.
    await expectStep(page, 'Set up YA-WAMF');
});

test('model step jumps to location step for unset coordinates and returns to model after saving', async ({ page }) => {
    const fake = new FakeBackend({
        installed: [{ id: MOBILENET }, { id: DINO, validated_inference_providers: ['cpu'], provider_preference_order: ['cpu'], preferred_inference_provider: 'cpu' }]
    });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await wizard(page).getByRole('button', { name: 'Set feeder location' }).click();
    await expectStep(page, 'Location and units');

    await wizard(page).getByText('Manual coordinates', { exact: true }).click();
    await latitude(page).fill(LAT);
    await longitude(page).fill(LON);
    await continueButton(page).click();

    await expectStep(page, 'Model and hardware');
    await modelSelect(page).selectOption(DINO);
    await expect(wizard(page).locator('[data-setup-model-location-status]')).toContainText('Oregon, United States');
    expect(errors).toEqual([]);
});

test('review offers direct Open in Settings links for incomplete integrations and notifications', async ({ page }) => {
    const fake = new FakeBackend({ settings: { ha_weather_enabled: true } });
    const errors = await openRerun(page, fake);
    const row = wizard(page).locator('ul li').filter({ hasText: 'Integrations' });
    await expect(row).toContainText('Home Assistant weather');
    const openBtn = row.locator('[data-setup-open-settings="/settings/integrations"]');
    await expect(openBtn).toHaveText('Open in Settings');
    await openBtn.click();

    await expect(wizard(page)).toHaveCount(0);
    await expect(page.locator('[data-fixture-navigated="/settings/integrations"]')).toBeVisible();

    // When both integrations and notifications need setup, both direct Settings buttons are offered.
    fake.notificationsIncomplete = true;
    await page.getByRole('button', { name: 'Open setup wizard' }).click();
    await expectStep(page, 'Review setup');
    await expect(wizard(page).locator('[data-setup-open-settings="/settings/integrations"]')).toBeVisible();
    await wizard(page).locator('[data-setup-open-settings="/settings/notifications"]').click();
    await expect(page.locator('[data-fixture-navigated="/settings/notifications"]')).toBeVisible();
    expect(errors).toEqual([]);
});

test('quality step defaults off, shows storage cost note, optional storage cap with custom preservation, and bird finder status', async ({ page }) => {
    const fake = new FakeBackend({
        settings: { media_cache_high_quality_event_snapshots: undefined, media_cache_max_size_mb: 15360 }
    });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Best available snapshots');
    const toggle = wizard(page).getByRole('checkbox', { name: /Best available event snapshots/ });
    await expect(toggle).not.toBeChecked();
    await expect(wizard(page).locator('[data-setup-quality-storage-note]')).toContainText('full-resolution frames');
    await expect(wizard(page).locator('[data-setup-quality-storage-cap]')).toHaveCount(0);
    await expect(wizard(page).locator('[data-setup-quality-finder="missing"]')).toContainText('No bird finder is installed yet');

    await toggle.check();
    const capSelect = wizard(page).getByLabel('Photo and video storage cap');
    await expect(capSelect).toHaveValue('15360');
    await capSelect.selectOption('10240');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{
        media_cache_high_quality_event_snapshots: true,
        media_cache_max_size_mb: 10240
    }]);

    // When a crop detector is installed, Quality reports it honestly.
    fake.installed.push({
        id: CROP_DETECTOR, ready: true, reason: 'ready', validated: true,
        validated_inference_providers: ['cpu'], provider_preference_order: ['cpu'], preferred_inference_provider: 'cpu'
    });
    await openSectionFromReview(page, 'Best available snapshots');
    await expect(wizard(page).locator('[data-setup-quality-finder="installed"]')).toContainText('A bird finder is installed');
    expect(errors).toEqual([]);
});

test('cameras step configures Feeder and Nest roles and prunes unticked camera roles', async ({ page }) => {
    const fake = new FakeBackend({ settings: { cameras: ['feeder', 'nestbox'], camera_roles: {} } });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Cameras');
    const nestRole = wizard(page).getByLabel('nestbox: bird role');
    await expect(nestRole).toHaveValue('feeder');
    await nestRole.selectOption('nest');
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites()).toEqual([{
        cameras: ['feeder', 'nestbox'],
        camera_roles: { nestbox: 'nest' }
    }]);

    // Unticking nestbox while keeping feeder ticked prunes the orphaned nest role.
    await openSectionFromReview(page, 'Cameras');
    await wizard(page).locator('[data-setup-camera-card="nestbox"] input[type="checkbox"]').uncheck();
    await continueButton(page).click();
    await expectStep(page, 'Review setup');
    expect(fake.settingsWrites().at(-1)).toEqual({
        cameras: ['feeder'],
        camera_roles: {}
    });
    expect(errors).toEqual([]);
});

test('first run syncs a non-English UI language chosen on Welcome to backend defaults after Account or Skip setup', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    const errors = await openFixture(page, fake);
    await expectStep(page, 'Set up YA-WAMF');
    await wizard(page).locator('#setup-language').selectOption('de');
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { level: 2, name: 'YA-WAMF einrichten' })).toBeVisible();
    await dialog.getByRole('button', { name: 'Loslegen' }).click();
    await dialog.getByRole('checkbox').check();
    await dialog.getByRole('button', { name: 'Weiter' }).click();

    await expect(dialog.getByRole('heading', { level: 2, name: /Frigate/ })).toBeVisible();
    expect(fake.settingsWrites()).toContainEqual({
        notification_language: 'de',
        ebird_locale: 'de'
    });
    expect(errors).toEqual([]);
});

test('first run Skip setup still syncs a non-English language chosen on Welcome', async ({ page }) => {
    const fake = new FakeBackend({ firstRun: true });
    const errors = await openFixture(page, fake);
    await expectStep(page, 'Set up YA-WAMF');
    await wizard(page).locator('#setup-language').selectOption('de');
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', { level: 2, name: 'YA-WAMF einrichten' })).toBeVisible();
    await dialog.getByRole('button', { name: 'Einrichtung überspringen' }).click();
    await dialog.getByRole('button', { name: 'Überspringen und App öffnen' }).click();

    await expect(dialog).toHaveCount(0);
    expect(fake.settingsWrites()).toContainEqual({
        notification_language: 'de',
        ebird_locale: 'de'
    });
    expect(errors).toEqual([]);
});

test('connection step saves optional browser link to Frigate and refreshes setup state', async ({ page }) => {
    const fake = new FakeBackend({ settings: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt' } });
    const errors = await openRerun(page, fake);
    await openSectionFromReview(page, 'Frigate & MQTT connection');
    const stateReadsBefore = fake.requests.filter((r) => r.path === '/api/setup/state').length;

    await wizard(page).locator('[data-setup-frigate-external-disclosure] summary').click();
    await wizard(page).getByLabel('Public Frigate URL').fill('https://frigate.example.com');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();
    await expect(wizard(page).getByText('Connected to Frigate 0.16.0')).toBeVisible();

    expect(fake.settingsWrites()).toEqual([{
        frigate_url: 'http://frigate:5000',
        frigate_external_url: 'https://frigate.example.com',
        mqtt_server: 'mqtt',
        mqtt_port: 1883,
        mqtt_auth: false,
        mqtt_username: ''
    }]);
    await expect.poll(() => fake.requests.filter((r) => r.path === '/api/setup/state').length).toBeGreaterThan(stateReadsBefore);
    expect(errors).toEqual([]);
});

test('an address the Compose file also sets is saved with a warning that a restart undoes it', async ({ page }) => {
    const fake = new FakeBackend({ settings: { frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', undone_at_restart: [] } });
    await openRerun(page, fake);
    await openSectionFromReview(page, 'Frigate & MQTT connection');
    const note = wizard(page).locator('[data-undone-at-restart]');
    await expect(wizard(page).getByLabel('Frigate URL', { exact: true })).toHaveValue('http://frigate:5000');
    await expect(note).toHaveCount(0);

    // What the server answers once the saved address differs from the one it started with.
    fake.settings.undone_at_restart = ['CLASSIFICATION__INFERENCE_PROVIDER', 'FRIGATE__FRIGATE_URL'];
    await wizard(page).getByLabel('Frigate URL', { exact: true }).fill('http://192.0.2.10:5000');
    await wizard(page).getByRole('button', { name: 'Save & test connection' }).click();

    await expect(note).toContainText('FRIGATE__FRIGATE_URL');
    await expect(note).toContainText('Compose file or .env');
    await expect(note).not.toContainText('INFERENCE_PROVIDER');
    await expect(continueButton(page)).toBeEnabled();
});
