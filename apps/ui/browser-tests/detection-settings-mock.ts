import { expect, type Page } from '@playwright/test';
import { openMoreOptions } from './settings-page-mock';

// A realistic Models tab: an Intel host with CPU, GPU and NPU routes, the
// registry's recommended lineup, both accurate bird finders and the fast
// fallback. Each test owns its counters, so saves and reads can be asserted.

const classifier = (model: Record<string, unknown>) => ({ artifact_kind: 'classifier', runtime: 'onnx', ...model });
const finder = (model: Record<string, unknown>) => ({
    artifact_kind: 'crop_detector', runtime: 'onnx', taxonomy_scope: 'system', advanced_only: true, ...model
});

const availableModels = [
    finder({
        id: 'bird_crop_detector', name: 'Bird Crop Detector', architecture: 'SSD-MobileNet V1 INT8',
        description: 'Fast bird-localization detector for generated thumbnail crops.', file_size_mb: 12.4,
        accuracy_tier: 'System', inference_speed: 'Fast', supported_inference_providers: ['cpu'], tier: 'fast',
        recommended_for: 'CPU-friendly cropped thumbnails.', estimated_ram_mb: 256, sort_order: 5, status: 'stable'
    }),
    finder({
        id: 'bird_crop_detector_accurate_yolox_tiny', name: 'Bird Crop Detector Accurate (YOLOX-Tiny)',
        architecture: 'YOLOX-Tiny', description: 'Higher-accuracy bird-localization detector.', file_size_mb: 19.3,
        accuracy_tier: 'Higher', inference_speed: 'Medium', tier: 'accurate', estimated_ram_mb: 512, sort_order: 6,
        supported_inference_providers: ['cpu', 'intel_cpu', 'cuda', 'intel_gpu', 'intel_npu'], status: 'experimental',
        recommended_for: 'Tighter generated thumbnail crops when CPU budget allows.'
    }),
    finder({
        id: 'bird_crop_detector_accurate_rfdetr_nano', name: 'Bird Finder (RF-DETR Nano)', architecture: 'RF-DETR Nano',
        description: 'Finds small and distant birds in full camera frames.', file_size_mb: 102.8,
        accuracy_tier: 'Higher', inference_speed: 'Slow', tier: 'accurate', estimated_ram_mb: 900, sort_order: 7,
        supported_inference_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'], status: 'experimental',
        recommended_for: 'Feeder cameras where birds are small in a wide, high-resolution frame.'
    }),
    classifier({
        id: 'mobilenet_v2_birds', name: 'MobileNet V2 (Fast)', architecture: 'MobileNetV2', runtime: 'tflite',
        description: 'Lightweight iNat bird classifier (~960 species).', file_size_mb: 3.4, accuracy_tier: 'Medium',
        inference_speed: 'Fast (~30ms)', supported_inference_providers: ['cpu'], tier: 'cpu_only',
        taxonomy_scope: 'birds_only', recommended_for: 'CPU and low-RAM devices.', estimated_ram_mb: 128,
        advanced_only: true, sort_order: 10, status: 'stable', recommended_threshold: 0.7
    }),
    classifier({
        id: 'rope_vit_b14_inat21', name: 'RoPE ViT-B14 (Medium Accuracy)', architecture: 'RoPE-ViT-B14-CAPI',
        description: 'Mid-tier iNat21 classifier for 10,000 species.', file_size_mb: 375, accuracy_tier: 'Very High (87%+)',
        inference_speed: 'Medium-Slow (~220-400ms)', supported_inference_providers: ['cpu', 'cuda', 'intel_cpu', 'intel_npu'],
        tier: 'medium', taxonomy_scope: 'wildlife_wide', recommended_for: 'Most setups.', estimated_ram_mb: 1536,
        advanced_only: false, sort_order: 17, status: 'experimental', recommended_threshold: 0.45
    }),
    classifier({
        id: 'convnext_large_inat21', name: 'ConvNeXt Large (High Accuracy)', architecture: 'ConvNeXt-Large-MLP',
        description: 'iNat21 classifier for 10,000 species.', file_size_mb: 760, accuracy_tier: 'Very High (90%+)',
        inference_speed: 'Slow (~500-800ms)', supported_inference_providers: ['cpu', 'cuda', 'intel_cpu', 'intel_npu'],
        tier: 'large', taxonomy_scope: 'wildlife_wide', recommended_for: 'General-purpose wildlife classification.',
        estimated_ram_mb: 2048, advanced_only: false, sort_order: 20, status: 'stable', recommended_threshold: 0.45
    }),
    classifier({
        id: 'eva02_large_inat21', name: 'EVA-02 Large (Elite Accuracy)', architecture: 'EVA-02-Large',
        description: 'iNat21 classifier for 10,000 species.', file_size_mb: 1200, accuracy_tier: 'Elite (91%+)',
        inference_speed: 'Slow (~1s)', supported_inference_providers: ['cpu', 'cuda', 'intel_cpu', 'intel_npu'],
        tier: 'advanced', taxonomy_scope: 'wildlife_wide', recommended_for: 'Hosts with more compute and RAM.',
        estimated_ram_mb: 3072, advanced_only: true, sort_order: 30, status: 'stable', recommended_threshold: 0.45
    })
];

const ROPE = 'rope_vit_b14_inat21';
const YOLOX = 'bird_crop_detector_accurate_yolox_tiny';
const RFDETR = 'bird_crop_detector_accurate_rfdetr_nano';

function installed(id: string, extra: Record<string, unknown> = {}) {
    return {
        id, path: `/data/models/${id}`, labels_path: `/data/models/${id}/labels.txt`, is_active: false,
        ready: true, reason: 'ready', validated: true, validation_reason: 'validated',
        validated_inference_providers: ['cpu'], provider_preference_order: ['cpu'], ...extra
    };
}

/** A range filter status as the server reports it; tests override only what their state needs. */
function rangeStatus(overrides: Record<string, unknown> = {}): Record<string, unknown> {
    return {
        enabled: false, filtering: false, reason: 'needs_ebird_key', problem: null, source: 'ebird',
        location_precision: 'exact', region_level_setting: 'county', ebird_configured: false, birdnet_enabled: true,
        region: null, species_in_range: null, region_species_total: null, heard_species: 0, heard_only_species: 0,
        refreshed_at: null, next_refresh_at: null, stale_after: null, refreshing: false, last_error: null,
        last_attempt_at: null, model: null, recent: { window_days: 30, fallback: 0, skipped: 0 },
        ...overrides
    };
}

export type RangeMock = {
    status?: Record<string, unknown>;
    /** Served after a refresh is requested; defaults to the same status. */
    afterRefresh?: Record<string, unknown>;
    preview?: Record<string, unknown>;
    previewFails?: boolean;
    skips?: Record<string, unknown>[];
};

export type DetectionMockOptions = {
    /** The tab to open; the range filter is in Detection, everything else these tests touch in Models. */
    tab?: 'detection' | 'models';
    range?: RangeMock;
    finderExecution?: Record<string, unknown>;
    savedFinder?: 'yolox_tiny' | 'rfdetr_nano';
    rfdetrInstalled?: boolean;
    saveFails?: boolean;
    /** Fields merged into every classifier status answer, e.g. a fallback reason the runtime reports. */
    statusExtra?: Record<string, unknown>;
    savedProvider?: string;
    savedFinderProvider?: string;
    /** The last device check the backend reports for the bird finder. */
    finderDeviceCheck?: Record<string, unknown>;
    /** RF-DETR's passing devices on this host, fastest first; the default is GPU, NPU, CPU. */
    rfdetrEvidence?: string[];
};

export type DetectionMockState = {
    rangeRefreshes: number;
    settingsReads: number;
    saves: Record<string, unknown>[];
    savedFinder: 'yolox_tiny' | 'rfdetr_nano';
    savedProvider: string;
    savedFinderProvider: string;
};

function classifierStatus(state: DetectionMockState, rfdetrInstalled: boolean, execution?: Record<string, unknown>, deviceCheck?: Record<string, unknown>) {
    const rfdetrChosen = state.savedFinder === 'rfdetr_nano';
    const finderInUse = rfdetrChosen && rfdetrInstalled ? RFDETR : YOLOX;
    return {
        loaded: true, error: null, labels_count: 10000, enabled: true, active_model_id: ROPE,
        image_execution_mode: 'subprocess', runtime_source: 'worker', selected_provider: state.savedProvider,
        active_provider: 'intel_npu', inference_backend: 'openvino', image_flavor: 'full',
        packaged_inference_providers: ['cpu', 'cuda', 'intel_cpu', 'intel_gpu', 'intel_npu'],
        host_available_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
        available_providers: ['cpu', 'intel_cpu', 'intel_npu'],
        provider_preference_order: ['intel_npu', 'intel_cpu', 'cpu'],
        openvino_available: true, intel_cpu_available: true, intel_gpu_available: true, intel_npu_available: true,
        cuda_available: false, cuda_provider_installed: true, cuda_hardware_available: false,
        resolved_live_workers: 1, resolved_background_workers: 1, active_model_estimated_ram_mb: 1536,
        host_device_eligibility: { verified_providers: ['cpu', 'intel_cpu', 'intel_npu'], generated_at: '2026-10-20T09:12:00Z' },
        personalized_rerank_enabled: false, personalization_feedback_rows: 4, personalization_manual_feedback_rows: 3, personalization_video_feedback_rows: 1, personalization_video_feedback_weight: 0.35, personalization_min_feedback_tags: 20,
        crop_detector: {
            last_execution: execution, device_check: deviceCheck,
            model_id: finderInUse, chosen_model_id: rfdetrChosen ? RFDETR : YOLOX, selected_tier: 'accurate',
            resolved_tier: 'accurate', installed: true, healthy: true, enabled_for_runtime: true,
            reason: rfdetrChosen && !rfdetrInstalled ? 'fallback_default_accurate' : 'ready'
        }
    };
}

export async function openDetectionSettings(page: Page, options: DetectionMockOptions = {}): Promise<DetectionMockState> {
    const rfdetrInstalled = options.rfdetrInstalled ?? true;
    const state: DetectionMockState = {
        rangeRefreshes: 0, settingsReads: 0, saves: [], savedFinder: options.savedFinder ?? 'yolox_tiny',
        savedFinderProvider: options.savedFinderProvider ?? 'auto',
        savedProvider: options.savedProvider ?? 'auto'
    };
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname === '/health' || url.pathname.startsWith('/api/'), route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path === '/api/settings' && request.method() === 'POST') {
            const body = request.postDataJSON() as Record<string, unknown>;
            if (options.saveFails) {
                return route.fulfill({ status: 500, json: { detail: 'Settings store unavailable' } });
            }
            state.saves.push(body);
            if (body.bird_crop_accurate_detector === 'yolox_tiny' || body.bird_crop_accurate_detector === 'rfdetr_nano') {
                state.savedFinder = body.bird_crop_accurate_detector;
            }
            if (typeof body.bird_crop_inference_provider === 'string') state.savedFinderProvider = body.bird_crop_inference_provider;
            if (typeof body.inference_provider === 'string') state.savedProvider = body.inference_provider;
            return route.fulfill({ json: { status: 'updated' } });
        }
        if (path === '/api/settings') {
            state.settingsReads++;
            return route.fulfill({ json: {
                frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883, mqtt_auth: false,
                trusted_proxy_hosts: ['*'], notifications_mode: 'standard',
                classification_threshold: 0.6, classification_min_confidence: 0.4,
                inference_provider: state.savedProvider, image_execution_mode: 'subprocess',
                bird_crop_accurate_detector: state.savedFinder,
                bird_crop_inference_provider: state.savedFinderProvider,
                range_filter_enabled: Boolean(options.range?.status?.enabled),
                range_filter_region_level: 'county'
            } });
        }
        if (path === '/api/range-filter/refresh' && request.method() === 'POST') {
            state.rangeRefreshes++;
            return route.fulfill({ json: { ...rangeStatus(options.range?.status), refreshing: true } });
        }
        if (path === '/api/range-filter/status') {
            const refreshed = state.rangeRefreshes > 0 && options.range?.afterRefresh;
            return route.fulfill({ json: rangeStatus(refreshed ? options.range?.afterRefresh : options.range?.status) });
        }
        if (path === '/api/range-filter/preview') {
            if (options.range?.previewFails) return route.fulfill({ status: 500, json: { detail: 'Preview store unavailable' } });
            return route.fulfill({ json: options.range?.preview ?? { available: false, window_days: 90, recently_seen: [], model_out_of_range_total: null, examples: [] } });
        }
        if (path === '/api/range-filter/skips') return route.fulfill({ json: { items: options.range?.skips ?? [] } });
        if (path === '/api/classifier/status') return route.fulfill({ json: { ...classifierStatus(state, rfdetrInstalled, options.finderExecution, options.finderDeviceCheck), ...(options.statusExtra ?? {}) } });
        if (path === '/api/models/available') return route.fulfill({ json: availableModels });
        if (path === '/api/models/installed') {
            return route.fulfill({ json: [
                installed(ROPE, { is_active: true, validated_inference_providers: ['cpu', 'intel_cpu', 'intel_npu'] }),
                installed('bird_crop_detector'),
                // No current evidence for YOLOX-Tiny; RF-DETR passed on the Intel GPU.
                installed(YOLOX, { validated_inference_providers: [], provider_preference_order: [] }),
                ...(rfdetrInstalled ? [installed(RFDETR, {
                    validated_inference_providers: options.rfdetrEvidence ?? ['cpu', 'intel_gpu', 'intel_npu'],
                    provider_preference_order: options.rfdetrEvidence ?? ['intel_gpu', 'intel_npu', 'cpu']
                })] : [])
            ] });
        }
        if (path.endsWith('/audio/sources')) return route.fulfill({ json: [] });
        if (path.endsWith('/frigate/config')) return route.fulfill({ json: { cameras: {} } });
        if (path.endsWith('/backfill/status')) return route.fulfill({ json: null });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/settings-backfill.html');
    const mobileNavigation = page.getByRole('combobox', { name: 'Settings section', exact: true });
    // The first open compiles the page and its tab on the dev server, which is slow under load.
    // Detection and Models are both parts of Identifying birds.
    const tab = options.tab ?? 'models';
    const sectionName = 'Identifying birds';
    await expect(mobileNavigation.or(page.getByRole('link', { name: sectionName, exact: true }))).toBeVisible({ timeout: 15_000 });
    if (await mobileNavigation.isVisible()) await mobileNavigation.selectOption('identification');
    else await page.getByRole('link', { name: sectionName, exact: true }).click();
    // Blocked species, the range filter, video checks and Hardware are under the section's More options.
    await openMoreOptions(page);
    if (tab === 'detection') return state;
    await expect(page.getByRole('heading', { name: 'Hardware', exact: true })).toBeVisible();
    return state;
}
