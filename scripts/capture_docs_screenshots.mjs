// Run from the repository root after starting the current UI on port 4189:
// APP_BRANCH=stable npm --prefix apps/ui run dev -- --host 127.0.0.1 --port 4189 --strictPort
// node scripts/capture_docs_screenshots.mjs [--settings-only | --garden-only]
// Every API response is local and read-only. This never connects to a live server.
import { createRequire } from 'node:module';
import { readFile, mkdir } from 'node:fs/promises';
import { resolve } from 'node:path';
const require = createRequire(resolve('apps/ui/package.json'));
const { chromium } = require('@playwright/test');
const base = process.env.DOCS_UI_URL ?? 'http://127.0.0.1:4189';
const baseUrl = new URL(base);
if (!['127.0.0.1', 'localhost'].includes(baseUrl.hostname) || !['http:', 'https:'].includes(baseUrl.protocol)
    || baseUrl.username || baseUrl.password || baseUrl.search || baseUrl.hash || baseUrl.pathname !== '/') {
    throw new Error('Documentation capture requires a local UI origin without credentials, a path, query or fragment');
}
const images = resolve('docs/images');
const gardenOnly = process.argv.includes('--garden-only');
// Only the Settings figures, for a change to Settings alone.
const settingsOnly = process.argv.includes('--settings-only');
const version = (await readFile('VERSION', 'utf8')).trim();
const catalog = JSON.parse(await readFile('scripts/fixtures/documentation-models.json', 'utf8'));
const DINO = 'dinov2_b14_inat21_metadata_336';
const runId = 'example-compatibility';
let gardenMockEnabled = gardenOnly;
const baseSettings = {
    garden_cameras: [], garden_motion_cameras: [], garden_labels: ['cat', 'dog'],
    garden_motion_confidence: 0.5, garden_automatic_naming: true, garden_naming_threshold: 0.8,
    beta_garden_animals: false,
    frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883,
    mqtt_auth: true, mqtt_username: 'feeder', mqtt_password: '***REDACTED***',
    cameras: ['feeder'], classification_threshold: 0.6, classification_min_confidence: 0.6,
    inference_provider: 'intel_npu', image_execution_mode: 'subprocess',
    location_latitude: null, location_longitude: null, location_automatic: false,
    media_cache_high_quality_event_snapshots: true, media_cache_clips: true,
    media_cache_retention_days: 0, media_cache_per_species_minimum: 0,
    media_cache_per_species_maximum: 50, media_cache_max_size_mb: 2048,
    retention_days: 0, maintenance_max_concurrent: 1,
    auth_enabled: true, auth_username: 'admin', public_access_enabled: false,
    birdnet_enabled: true, birdnet_url: 'http://birdnet-go:8080',
    ebird_enabled: false, inaturalist_enabled: false, birdweather_enabled: false,
    llm_enabled: false, telemetry_enabled: false, notifications_filter_min_confidence: 0.7,
    appearance_color_theme: 'bluetit', appearance_font_theme: 'system',
};
const currentSettings = () => ({
    ...baseSettings,
    beta_garden_animals: gardenMockEnabled,
    garden_cameras: gardenMockEnabled ? ['feeder'] : [],
});
const status = {
    loaded: true, enabled: true, error: null, labels_count: 10000,
    active_model_id: DINO, effective_model_id: DINO, runtime_source: 'worker',
    active_provider: 'intel_npu', selected_provider: 'intel_npu', inference_backend: 'openvino',
    image_execution_mode: 'subprocess', image_flavor: 'intel',
    available_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
    host_available_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
    packaged_inference_providers: ['cpu', 'intel_cpu', 'intel_gpu', 'intel_npu'],
    intel_gpu_available: true, intel_npu_available: true, cuda_available: false,
    active_model_validated_providers: ['cpu', 'intel_npu'],
    provider_preference_order: ['intel_npu', 'cpu'], validated_provider_preference_order: ['intel_npu', 'cpu'],
    host_device_eligibility: { verified_providers: ['cpu', 'intel_npu'] },
};
const matrix = {
    run_id: runId, image_flavor: 'intel', generated_at: '2026-10-10T16:49:09Z', image_count: 24,
    providers: ['cpu', 'intel_npu'], devices: ['cpu', 'intel_npu'],
    models: { [DINO]: { baseline_provider: 'cpu', best_provider: 'intel_npu', providers: {
        cpu: { compiles: true, ok: true, baseline: true, images_evaluated: 24 },
        intel_npu: { compiles: true, ok: true, finite: true, matches_cpu: true, images_compared: 24, latency_ms: 120.4 },
    } } },
};
const compatibility = {
    run_id: runId, finished_at: '2026-10-10T16:49:09Z', duration_seconds: 564,
    models: [{ model_id: DINO, active_provider: 'intel_npu', requested_provider: 'validation_sweep', ready: true,
        validated_providers: ['cpu', 'intel_npu'], failed_providers: [], images_evaluated: 24,
        top1_accuracy: 0, top3_accuracy: 0, top5_accuracy: 0, abstention_rate: 0, high_confidence_unknown_rate: 0,
        mean_latency_ms: 120.4, p50_latency_ms: 120.4, p95_latency_ms: 120.4, shared_core_top1: 0, regional_top1: 0, warnings: [] }],
};
const records = [
    { frigate_event: 'doc-dunnock', display_name: 'Prunella modularis', scientific_name: 'Prunella modularis', common_name: 'Dunnock', camera_name: 'feeder', detection_time: '2026-10-11T08:00:00Z', score: 0.96, has_clip: true },
    { frigate_event: 'doc-robin', display_name: 'Erithacus rubecula', scientific_name: 'Erithacus rubecula', common_name: 'European Robin', camera_name: 'feeder', detection_time: '2026-10-11T07:00:00Z', score: 0.57, has_clip: false },
];
const visits = records.map((record, i) => ({ visit_id: record.frigate_event, start_time: record.detection_time, end_time: record.detection_time, capture_count: i ? 1 : 3, best_score: record.score, needs_review: Boolean(i), audio_confirmed: false, representative: record, latest: record, peak_capture: null }));
const monthRecords = Array.from({ length: 12 }, (_,i) => ({ ...records[i % 2], frigate_event: `${records[i % 2].frigate_event}-month-${i}`, score: 0.96, detection_time: new Date(Date.parse('2026-10-11T08:00:00Z') - Math.floor(i / 2) * 86_400_000 - (i % 2) * 3_600_000).toISOString() }));
const speciesRows = records.map((r, i) => ({ species: r.scientific_name, common_name: r.common_name, scientific_name: r.scientific_name, window_count: i ? 6 : 8, window_visit_count: 6, window_prev_count: 0, window_prev_visit_count: 0, window_delta: 1, window_percent: 0, window_avg_confidence: r.score, window_camera_count: 1, window_first_seen: i ? '2026-10-06T07:00:00Z' : '2026-10-06T08:00:00Z', window_last_seen: r.detection_time, reported_nearby: true }));
const audioSummary = { total: 3, species_count: 1, source_count: 1, top_species: [{ species: 'European Robin', scientific_name: 'Erithacus rubecula', count: 3, avg_confidence: 0.93, max_confidence: 0.95, first_heard: '2026-10-11T07:30:00Z', last_heard: '2026-10-11T07:34:00Z' }], daily_counts: [{ date: '2026-10-11', count: 3 }], hourly_counts: Array.from({ length: 24 }, (_,hour) => ({ hour, count: hour === 8 ? 3 : 0 })), sources: [{ source_name: 'Garden microphone', count: 3, last_heard: '2026-10-11T07:34:00Z' }] };

const gardenMotionId = 'a'.repeat(32);
const gardenMotionId2 = 'b'.repeat(32);
const gardenFoxId1 = 'c'.repeat(32);
const gardenFoxId2 = 'd'.repeat(32);
const gardenCaptures = [
    {
        id: gardenMotionId, camera: 'patio', frigate_label: 'animal', observed_at: '2026-10-11T07:10:00Z',
        status: 'pending', reviewed_at: null, snapshot_url: `/api/garden/${gardenMotionId}/snapshot`, crop_url: null,
        source_kind: 'motion',
        motion_source: {
            camera: 'patio', clip_start: 1791702595, clip_end: 1791702605, frame_index: 1, frame_offset: 3.2,
            clip_sha256: 'e'.repeat(64), image_sha256: 'f'.repeat(64), detector_sha256: '1'.repeat(64),
            detector_score: 0.78, box_xywh: [0.34, 0.28, 0.22, 0.36], animal_confidence: 0.5
        },
        automatic_check: null, automatic_check_overridden: false, review_token: '2'.repeat(64),
        owner_identification: null, identification: null, clip_event: `garden_${gardenMotionId}`,
        photo_kept: false, clip_kept: false
    },
    {
        id: gardenMotionId2, camera: 'patio', frigate_label: 'animal', observed_at: '2026-10-11T07:09:00Z',
        status: 'pending', reviewed_at: null, snapshot_url: `/api/garden/${gardenMotionId2}/snapshot`, crop_url: null,
        source_kind: 'motion',
        motion_source: {
            camera: 'patio', clip_start: 1791702535, clip_end: 1791702545, frame_index: 2, frame_offset: 4.1,
            clip_sha256: '3'.repeat(64), image_sha256: '4'.repeat(64), detector_sha256: '1'.repeat(64),
            detector_score: 0.74, box_xywh: [0.34, 0.28, 0.22, 0.36], animal_confidence: 0.5
        },
        automatic_check: null, automatic_check_overridden: false, review_token: '5'.repeat(64),
        owner_identification: null, identification: null, clip_event: `garden_${gardenMotionId2}`,
        photo_kept: false, clip_kept: false
    },
    {
        id: gardenFoxId1, camera: 'patio', frigate_label: 'cat', observed_at: '2026-10-11T06:07:30Z',
        status: 'confirmed', reviewed_at: '2026-10-11T06:08:00Z',
        snapshot_url: `/api/garden/${gardenFoxId1}/snapshot`, crop_url: `/api/garden/${gardenFoxId1}/crop`,
        source_kind: 'frigate_event', motion_source: null,
        automatic_check: {
            outcome: 'animal', checked_at: '2026-10-11T06:07:35Z', provider: 'intel_npu', devices: ['NPU'],
            input_kind: 'tracked_crop', box_xywh: [0.22, 0.18, 0.42, 0.54], frame_size: [1280, 720],
            bird_mass: 0.01, animal_mass: 0.96, human_mass: 0.0, blank_mass: 0.02, other_mass: 0.01,
            decision_reason: null
        },
        automatic_check_overridden: false, review_token: '6'.repeat(64),
        owner_identification: null,
        identification: {
            outcome: 'suggestion', reason: 'confident', review: 'accepted', automatic: true,
            name: 'Red fox', scientific_name: 'Vulpes vulpes', rank: 'species', score: 0.93,
            country: 'GBR', variant: '4.0.3a', provider: 'intel_npu', devices: ['NPU'],
            output_index: 42, input_kind: 'tracked_crop', box_xywh: [0.22, 0.18, 0.42, 0.54],
            frame_size: [1280, 720], identified_at: '2026-10-11T06:07:35Z'
        },
        scientific_name: 'Vulpes vulpes', clip_event: 'doc-garden-fox-1', photo_kept: true, clip_kept: true
    },
    {
        id: gardenFoxId2, camera: 'patio', frigate_label: 'cat', observed_at: '2026-10-11T06:07:05Z',
        status: 'confirmed', reviewed_at: '2026-10-11T06:07:45Z',
        snapshot_url: `/api/garden/${gardenFoxId2}/snapshot`, crop_url: `/api/garden/${gardenFoxId2}/crop`,
        source_kind: 'frigate_event', motion_source: null,
        automatic_check: null, automatic_check_overridden: false, review_token: '7'.repeat(64),
        owner_identification: null,
        identification: {
            outcome: 'suggestion', reason: 'confident', review: 'accepted', automatic: true,
            name: 'Red fox', scientific_name: 'Vulpes vulpes', rank: 'species', score: 0.91,
            country: 'GBR', variant: '4.0.3a', provider: 'intel_npu', devices: ['NPU'],
            output_index: 42, input_kind: 'tracked_crop', box_xywh: [0.24, 0.20, 0.40, 0.50],
            frame_size: [1280, 720], identified_at: '2026-10-11T06:07:12Z'
        },
        scientific_name: 'Vulpes vulpes', clip_event: 'doc-garden-fox-2', photo_kept: true, clip_kept: true
    }
];

const gardenPlaceholderSvg = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="640" height="480" fill="#2d4c2b"/><rect x="150" y="100" width="260" height="250" rx="12" fill="#3f6239" stroke="#84cc16" stroke-width="2" stroke-opacity="0.35"/></svg>';

const captured = [];
const errors = [];
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1280, height: gardenOnly ? 2400 : 1800 }, locale: 'en-GB', timezoneId: 'Europe/London', deviceScaleFactor: 1, reducedMotion: 'reduce', serviceWorkers: 'block' });
await context.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => document.documentElement.classList.add('dark', 'theme-bluetit'));
});
// Install first: handlers below may mock local API calls, and all other local
// assets fall through to Vite. No remote image, font or API may reach a host.
await context.route('**/*', route => new URL(route.request().url()).origin === baseUrl.origin ? route.fallback() : route.abort());
await context.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
await context.route('https://fonts.gstatic.com/**', route => route.abort());
let firstRun = false;
const now = '2026-10-11T09:00:00Z';
const nowSec = Math.floor(Date.parse(now) / 1000);
const telemetryPoints = Array.from({ length: 36 }, (_, idx) => {
    const at = nowSec - (35 - idx) * 50;
    const wave = Math.sin(idx * 0.45);
    const cpu = Number((18.5 + wave * 5.2 + (idx % 3)).toFixed(1));
    const npu = Number((11.4 + Math.cos(idx * 0.5) * 6.8 + (idx % 4)).toFixed(1));
    return {
        at,
        cpu_percent: cpu,
        accelerator_percent: npu,
        app_cpu_percent: Number((cpu * 0.62).toFixed(1)),
        other_cpu_percent: Number((cpu * 0.38).toFixed(1)),
        accelerators: { intel_npu: npu }
    };
});
const telemetryHistory = {
    sampled_at: now,
    window_seconds: 1800,
    interval_seconds: 5,
    host: { memory_total_bytes: 8589934592, cpu_count: 4 },
    accelerator: { kind: 'npu', label: 'Intel NPU' },
    accelerators: [{ id: 'intel_npu', kind: 'npu', label: 'Intel NPU', scope: 'device', unreadable: null }],
    points: telemetryPoints,
    processes: [
        { pid: 101, role: 'main', label: 'yawamf-api', cpu_percent: 4.2, rss_bytes: 214 * 1024 * 1024, accelerator: null },
        { pid: 102, role: 'live_worker', label: 'live-0', cpu_percent: 6.1, rss_bytes: 298 * 1024 * 1024, accelerator: { kind: 'npu', label: 'Intel NPU' } },
        { pid: 103, role: 'background_worker', label: 'bg-0', cpu_percent: 2.3, rss_bytes: 184 * 1024 * 1024, accelerator: { kind: 'npu', label: 'Intel NPU' } },
    ],
    app_rss_bytes: 696 * 1024 * 1024,
    drm_diagnostics: []
};
const healthyConnections = {
    mqtt: { state: 'connected', server: 'mqtt', port: 1883, connected_since: '2026-10-10T09:00:00Z' },
    frigate: { state: 'reachable', url: 'http://frigate:5000', checked_at: now, availability: 'online' },
    generated_at: now
};
const health = {
    startup_started_at: '2026-10-10T09:00:00Z', status: 'ok', version, timestamp: now, uptime_seconds: 86400,
    mqtt_connected: true, frigate_available: true, classifier_loaded: true,
    classifier: status, video_classifier: { pending: 0, active: 0 },
    event_pipeline: { started_events: 14, completed_events: 12, dropped_events: 0, critical_failures: 0, status: 'ok', recent_filtered: [], recent_faults: [], recent_held_back: [] },
    ml: {
        runtimes: { tflite: { installed: true }, onnx: { installed: true } },
        live_image: { status: 'ok', queued: 0, in_flight: 0, max_concurrent: 2, abandoned: 0 },
        background_image: { status: 'ok', queued: 0, in_flight: 0, abandoned: 0, background_throttled: false }
    },
    naming: {
        species_reference: { available: true, taxon_count: 11276 },
        species_catalog: { available: true, species_count: 11276, artifacts: [], active_release: { sources: [] } },
        localized_names: { locales: { de: 1, es: 1, fr: 1, it: 1, ja: 1, pt: 1, ru: 1, zh: 1 } }
    },
    notification_dispatcher: { dropped_jobs: 0, queue_size: 0, queue_max: 100 },
    db_pool: { acquire_wait_max_ms: 4, acquire_timeouts: 0 },
    startup_warnings: [],
    services: {}
};
const recentCaptures = [
    { capture_kind: 'bird', capture_id: 'doc-dunnock', camera: 'feeder', observed_at: '2026-10-11T08:00:00Z', outcome: 'identified', display_name: 'Dunnock', scientific_name: 'Prunella modularis', score: 0.96, decision_reason: 'above_threshold', has_recorded_steps: true, recorded_steps_count: 6, has_issues: false, last_recorded_at: '2026-10-11T08:00:02Z' },
    { capture_kind: 'garden', capture_id: gardenFoxId1, camera: 'patio', observed_at: '2026-10-11T06:07:30Z', outcome: 'confirmed', display_name: 'Red fox', scientific_name: 'Vulpes vulpes', score: 0.93, decision_reason: 'above_threshold', has_recorded_steps: true, recorded_steps_count: 5, has_issues: false, last_recorded_at: '2026-10-11T06:07:35Z' },
    { capture_kind: 'bird', capture_id: 'doc-robin', camera: 'feeder', observed_at: '2026-10-11T07:00:00Z', outcome: 'unknown_bird', display_name: null, scientific_name: null, score: 0.57, decision_reason: 'below_threshold', has_recorded_steps: false, recorded_steps_count: 0, has_issues: false, last_recorded_at: null }
];
const dunnockDiagnosticLog = {
    schema_version: '2026-12-20.capture-diagnostic-log.v1',
    generated_at: now,
    app_version: version,
    capture_kind: 'bird',
    capture_id: 'doc-dunnock',
    trace_source: 'recorded',
    trace_truncated: false,
    summary: {
        camera: 'feeder',
        observed_at: '2026-10-11T08:00:00Z',
        outcome: 'identified',
        display_name: 'Dunnock',
        scientific_name: 'Prunella modularis',
        score: 0.96,
        model_id: DINO,
        provider: 'intel_npu',
        source_kind: 'frigate_event',
        has_snapshot: true,
        has_clip: true,
        decision_reason: 'above_threshold'
    },
    steps: [
        { id: 'trigger', timestamp: '2026-10-11T08:00:00.000Z', stage: 'trigger', title: 'Frigate sent the event', status: 'info', summary: 'Completed bird event on feeder', data: { camera: 'feeder', frigate_label: 'bird' } },
        { id: 'media', timestamp: '2026-10-11T08:00:00.280Z', stage: 'media', title: 'Fetched Frigate snapshot', status: 'ok', duration_ms: 84, summary: 'Full-frame snapshot 1280×720', data: { source: 'frigate_snapshot', width: 1280, height: 720 } },
        { id: 'crop', timestamp: '2026-10-11T08:00:00.340Z', stage: 'crop', title: 'Located bird in frame', status: 'ok', duration_ms: 31, summary: 'Tracked bird crop extracted', data: { detector: 'yolox_tiny', box: [0.28, 0.21, 0.38, 0.44] } },
        { id: 'classify', timestamp: '2026-10-11T08:00:00.510Z', stage: 'classification', title: 'Identified as Dunnock', status: 'ok', duration_ms: 118, summary: 'Prunella modularis · 96.0% on Intel NPU', data: { model_id: DINO, provider: 'intel_npu', score: 0.96 } },
        { id: 'policy', timestamp: '2026-10-11T08:00:00.540Z', stage: 'policy', title: 'Saved under its name', status: 'ok', summary: 'Above naming threshold (60%)', data: { decision_reason: 'above_threshold', threshold: 0.6 } },
        { id: 'notify', timestamp: '2026-10-11T08:00:00.620Z', stage: 'notification', title: 'Notification held back by channel rules', status: 'veto', summary: 'Minimum confidence filter is 70%, or no channel enabled', data: { channels: 0 } }
    ],
    evidence: { frigate: { id: 'doc-dunnock', camera: 'feeder' }, classification: { model_id: DINO, provider: 'intel_npu', score: 0.96 } }
};
const supportSnapshot = {
    schema_version: '2026-12-20.system-support-snapshot.v1',
    generated_at: now,
    app_version: version,
    health,
    connections: healthyConnections,
    measured_problems: [],
    system_telemetry: telemetryHistory,
    recent_captures: recentCaptures
};
const systemStatusSnapshot = {
    revision: 1,
    generated_at: now,
    startup_instance_id: 'docs-fixture',
    version,
    overall: { state: 'ok', cause: 'ok', subsystem: null },
    subsystems: [
        { key: 'mqtt', state: 'ok', cause: 'connected' },
        { key: 'frigate', state: 'ok', cause: 'reachable' },
        { key: 'classifier', state: 'ok', cause: 'running' },
        { key: 'audio', state: 'ok', cause: 'listening' },
        { key: 'notifications', state: 'ok', cause: 'configured' }
    ],
    jobs_summary: { running: 0, queued: 0, progress: null },
    jobs: { captured_at: now, items: [], lanes: [] },
    analysis: { pending: 0, active: 0, circuit_open: false },
    model: { state: 'ok', cause: 'ready', revision: 'docs' },
    connections: healthyConnections,
    cameras: null,
    telemetry: {
        sampled_at: nowSec,
        cpu_percent: 18.5,
        accelerator_percent: 11.4,
        accelerator_kind: 'npu',
        accelerator_label: 'Intel NPU'
    },
    diagnostics_revision: 0,
    incident_revision: 'docs-ok',
    health_revision: 'docs-ok'
};
await context.route(url => url.origin === baseUrl.origin && (url.pathname === '/health' || url.pathname.startsWith('/api/')), async route => {
    const request = route.request(); const reqUrl = new URL(request.url()); const path = reqUrl.pathname;
    if (path === '/api/auth/session-cookie') return route.fulfill({ json: { status: 'ok' } });
    if (path === '/api/auth/stream-ticket' && request.method() === 'POST') return route.fulfill({ json: { ticket: 'documentation-fixture-stream', expires_in_seconds: 60 } });
    if (request.method() !== 'GET') throw new Error(`Read-only screenshot fixture rejected ${request.method()} ${path}`);
    const json = payload => route.fulfill({ json: payload });
    if (path === '/api/sse') return route.fulfill({ contentType: 'text/event-stream', body: 'retry: 600000\n\n' });
    if (path === '/health') return json(health);
    if (path === '/api/version') return json({ version, base_version: version, branch: 'stable', git_hash: 'unknown' });
    if (path === '/api/auth/status') return json({ auth_required: true, public_access_enabled: false, is_authenticated: true, needs_initial_setup: firstRun, username: 'admin', show_camera_names: true, share_audio: true, share_photos: true, garden_animals_enabled: gardenMockEnabled });
    if (path === '/api/settings') return json(currentSettings());
    if (path === '/api/status') return json(systemStatusSnapshot);
    if (path === '/api/debug/system') return json({ disk_usage: [128_000_000_000, 42_000_000_000, 86_000_000_000] });
    if (path === '/api/diagnostics/health') return json({ generated_at: now, health, connections: healthyConnections, measured_problems: [] });
    if (path === '/api/diagnostics/connections') return json(healthyConnections);
    if (path === '/api/diagnostics/snapshot') return json(supportSnapshot);
    if (path === '/api/diagnostics/captures/recent') {
        const kind = reqUrl.searchParams.get('kind');
        return json({ generated_at: now, items: recentCaptures.filter(item => !kind || item.capture_kind === kind) });
    }
    if (path.startsWith('/api/diagnostics/captures/bird/')) return json(dunnockDiagnosticLog);
    if (path === '/api/garden/identification') return json({ country: 'GBR', catalogue_ready: true, busy: false, error: null, models: [{ variant: '4.0.3a', installed: gardenMockEnabled, size_bytes: 223998782 }, { variant: '4.0.3b', installed: gardenMockEnabled, size_bytes: 223999179 }] });
    if (path === '/api/garden/motion') return json({ cameras: [], installed: false, model_bytes: 101228666, catalogue_ready: true, busy: false, state: 'disabled', message: 'Motion collection is off. Enable it for a garden camera to collect review photos.', interval_seconds: 10, catchup_seconds: 600, queue_limit: 24, photo_limit: 128, photo_retention_days: 3, animal_confidence: 0.5 });
    if (path === '/api/garden/visits') {
        const statusFilter = reqUrl.searchParams.get('status') ?? 'reviewable';
        const matching = gardenCaptures.filter(item => statusFilter === 'reviewable' ? (item.status === 'confirmed' || item.status === 'pending') : item.status === statusFilter);
        const groups = statusFilter === 'pending'
            ? [{ id: gardenMotionId, kind: 'position', capture_count: 2, start_time: gardenCaptures[1].observed_at, end_time: gardenCaptures[0].observed_at, representative: gardenCaptures[0] }]
            : statusFilter === 'confirmed'
                ? [{ id: gardenFoxId1, kind: 'visit', capture_count: 2, start_time: gardenCaptures[3].observed_at, end_time: gardenCaptures[2].observed_at, representative: gardenCaptures[2] }]
                : [
                    { id: gardenMotionId, kind: 'position', capture_count: 2, start_time: gardenCaptures[1].observed_at, end_time: gardenCaptures[0].observed_at, representative: gardenCaptures[0] },
                    { id: gardenFoxId1, kind: 'visit', capture_count: 2, start_time: gardenCaptures[3].observed_at, end_time: gardenCaptures[2].observed_at, representative: gardenCaptures[2] }
                ];
        return json({ visits: groups, total: groups.length, capture_total: matching.length, limit: 24, offset: 0, awaiting_check: 0 });
    }
    if (path.startsWith('/api/garden/visits/') && path.endsWith('/captures')) {
        const visitId = decodeURIComponent(path.split('/')[4] ?? '');
        const items = visitId === gardenMotionId ? [gardenCaptures[0], gardenCaptures[1]] : [gardenCaptures[2], gardenCaptures[3]];
        return json({ items, total: items.length, offset: 0, limit: 128 });
    }
    if (path === '/api/garden/timeline') {
        const statusFilter = reqUrl.searchParams.get('status') ?? 'reviewable';
        const items = gardenCaptures.filter(item => statusFilter === 'reviewable' || item.status === statusFilter);
        return json({ items, total: items.length, offset: 0, limit: 48 });
    }
    if (path.startsWith('/api/garden/captures/')) {
        const id = path.split('/')[4];
        return json(gardenCaptures.find(item => item.id === id) ?? gardenCaptures[2]);
    }
    if (/^\/api\/garden\/[a-f0-9]{32}\/(snapshot|crop)$/.test(path)) {
        return route.fulfill({ contentType: 'image/svg+xml', body: gardenPlaceholderSvg });
    }
    if (path === '/api/garden') return json({ items: [], total: 0, offset: 0, limit: 8 });
    if (path === '/api/classifier/status') return json(status);
    if (path === '/api/models/available') return json(catalog.available);
    if (path === '/api/models/installed') return json(catalog.installed);
    if (path === '/api/diagnostics/model-eval/runs') return json({ active: null, runs: [{ run_id: runId, status: 'completed', model_count: 1 }] });
    if (path === `/api/diagnostics/model-eval/runs/${runId}`) return json(compatibility);
    if (path.endsWith('/device_matrix.json')) return json(matrix);
    if (path.endsWith('.jpg')) {
        const photo = path.includes('robin') ? 'robin' : 'dunnock';
        return route.fulfill({ contentType: 'image/jpeg', body: await readFile(`${images}/fixtures/feeder-${photo}.jpg`) });
    }
    if (path === '/api/stats/daily-summary') return json({ window: 'rolling', window_start: '2026-10-10T10:00:00Z', window_end: now, total_count: 4, visit_count: 2, species_count: 2, unknown_visit_count: 0, capture_count: 4, unresolved_count: 1, counted_birds: 0, counted_captures: 0, audio_confirmations: 0, camera_visits: [{ camera: 'feeder', visits: 2, last_seen: records[0].detection_time }], hourly_distribution: Array.from({ length: 24 }, (_,hour) => hour === 9 ? 3 : hour === 8 ? 1 : 0), hourly_visits: Array.from({ length: 24 }, (_,hour) => hour === 9 || hour === 8 ? 1 : 0), latest_detection: records[0], top_species: records.map((r,i) => ({ species: r.scientific_name, scientific_name: r.scientific_name, common_name: r.common_name, count: i ? 1 : 3, visit_count: 1, latest_event: r.frigate_event, last_seen: r.detection_time })) });
    if (path === '/api/audio/summary') return json(audioSummary);
    if (path === '/api/audio/history') return json({ total: 3, limit: 25, offset: 0, items: [0,1,2].map(i => ({ id: i+1, birdnet_id: null, species: 'European Robin', scientific_name: 'Erithacus rubecula', confidence: 0.93, timestamp: `2026-10-11T07:3${i*2}:00Z`, source_name: 'Garden microphone', sensor_id: 'garden', is_hidden: false })) });
    if (path === '/api/audio/activity-heatmap') return json({ span: 'month', window_start: '2026-09-12T00:00:00Z', window_end: now, total_count: 3, max_cell_count: 3, cells: [{ day_of_week: 6, hour: 8, count: 3 }] });
    if (path === '/api/audio/recent') return json([]);
    if (path === '/api/audio/species') return json({ span: 'month', window_start: '2026-10-01T00:00:00Z', window_end: now, species: [{ species: 'European Robin', scientific_name: 'Erithacus rubecula', heard_count: 3, heard_prev_count: 0, heard_delta: 3, heard_percent: 0, avg_confidence: 0.93, last_heard: '2026-10-11T07:34:00Z' }] });
    if (path === '/api/leaderboard/species') {
        const span = reqUrl.searchParams.get('span') ?? 'month';
        return json({
            span,
            species: span === 'day' ? speciesRows.map(r => ({ ...r, reported_nearby: null })) : speciesRows,
            window_start: span === 'day' ? '2026-10-10T10:00:00Z' : '2026-09-12T00:00:00Z',
            window_end: now,
            nearby_check: 'off',
            nearby_radius_km: null,
            nearby_days_back: null,
            previous_window_complete: false,
        });
    }
    if (path === '/api/leaderboard/portraits') return json({ span: 'month', portraits: records.map(r => ({ species: r.scientific_name, scientific_name: r.scientific_name, frigate_event: r.frigate_event, image_url: `/api/frigate/${r.frigate_event}/snapshot.jpg` })) });
    if (path === '/api/stats/detections/timeline') return json({ span: 'month', bucket: 'day', points: Array.from({ length: 6 }, (_,i) => ({ bucket_start: `2026-10-${String(6+i).padStart(2,'0')}T00:00:00Z`, label: `${6+i} Oct`, count: 2, unique_species: 2 })), total_count: 12, window_start: '2026-09-12T00:00:00Z', window_end: now, compare_series: [], weather: [] });
    if (path === '/api/stats/detections/activity-heatmap') return json({ span: 'month', window_start: '2026-09-12T00:00:00Z', window_end: now, total_count: 12, max_cell_count: 1, cells: Array.from({ length: 12 }, (_,i) => ({ day_of_week: 1 + Math.floor(i/2), hour: i % 2 ? 9 : 8, count: 1 })) });
    if (path === '/api/leaderboard/analysis') return route.fulfill({ status: 204 });
    if (path.includes('/species/') && path.endsWith('/info')) return json({ scientific_name: path.includes('Prunella') ? 'Prunella modularis' : path.includes('Vulpes') ? 'Vulpes vulpes' : 'Erithacus rubecula', common_name: path.includes('Prunella') ? 'Dunnock' : path.includes('Vulpes') ? 'Red fox' : 'European Robin', thumbnail_url: null });
    if (path === '/api/species/search') return json(records.map(r => ({ id: r.scientific_name, display_name: r.common_name, scientific_name: r.scientific_name, common_name: r.common_name })));
    if (path.includes('/new-species')) return json({ items: [], total: 0 });
    if (path === '/api/ebird/notable-nearby') return json({ species: [], available: false, reason: 'not_configured' });
    if (path.endsWith('/snapshot/status')) return json({ available: true, source: 'frigate_snapshot_cropped', high_quality_bird_crop_enabled: true });
    if (path.endsWith('/snapshot/candidates')) return json({ event_id: 'dunnock', current_source: 'frigate_snapshot_cropped', current_candidate_id: 'dunnock__saved', candidates: [{ candidate_id: 'dunnock__saved', source_mode: 'retained_photo', clip_variant: 'retained_snapshot', frame_index: 0, ranking_score: 0, selected: true, image_url: '/api/frigate/dunnock/snapshot.jpg', thumbnail_url: '/api/frigate/dunnock/thumbnail.jpg' }], birds: [] });
    if (path === '/api/events') return json(reqUrl.searchParams.get('limit') === '400' ? monthRecords : records);
    if (path === '/api/visits') return json({ total: visits.length, capture_total: 4, gap_seconds: 60, visits });
    if (/\/visits\/.+\/captures$/.test(path)) return json({ total: 3, captures: [0,1,2].map(i => ({ ...records[0], frigate_event: i ? `doc-dunnock-${i}` : 'doc-dunnock', detection_time: new Date(Date.parse(records[0].detection_time) + i * 11_000).toISOString() })) });
    if (path === '/api/audio/heard-groups') return json({ call_count: 3, gap_seconds: 60, correlation_window_seconds: 60, truncated: false, matched_visits: [], groups: [{ species: 'European Robin', scientific_name: 'Erithacus rubecula', source_name: 'Garden microphone', call_count: 3, first_heard: '2026-10-11T07:30:00Z', last_heard: '2026-10-11T07:34:00Z', best_heard: '2026-10-11T07:32:00Z', best_confidence: 0.93, best_birdnet_id: null }] });
    if (path === '/api/events/review-queue') return json({ window: 'rolling', window_start: '2026-10-10T10:00:00Z', window_end: now, items: [{ event: records[1], reason: 'low_score', species_sightings: null }], total: 1, unresolved_count: 1, additional_new_species_count: 0 });
    if (path === '/api/events/count') return json({ count: records.length, visit_count: visits.length });
    if (path === '/api/events/hidden-count') return json({ hidden_count: 0 });
    if (path.startsWith('/api/audio/context/') || path.includes('/conversation')) return json([]);
    if (path === '/api/setup/state') return json({ initial_setup_complete: !firstRun, sections: [
        { id: 'account', status: 'ok', detail_code: 'account_password_protected' },
        { id: 'connection', status: 'ok', detail_code: 'connection_ready', detail_values: { url: baseSettings.frigate_url } },
        { id: 'cameras', status: 'ok', detail_code: 'cameras_count', detail_values: { count: 1 } },
        { id: 'model', status: 'ok', detail_code: 'model_selected', detail_values: { model: 'DINOv2 B/14 with location' } },
        { id: 'quality', status: 'optional', detail_code: 'quality_best' },
        { id: 'integrations', status: 'optional', detail_code: 'integrations_none' },
    ] });
    if (path.endsWith('/jobs')) return json({ items: [], lanes: [], captured_at: now });
    if (path.endsWith('/system-telemetry/history')) return json(telemetryHistory);
    if (path.endsWith('/frigate/config')) return json({ cameras: { feeder: { record: { enabled: true } } } });
    if (path.endsWith('/backfill/status')) return json(null);
    if (path.endsWith('/audio/sources')) return json([]);
    if (path.endsWith('/labels')) return json({ labels: ['Prunella modularis', 'Erithacus rubecula'] });
    if (path.endsWith('/filters')) return json({ cameras: ['feeder'], species: records.map(r => ({ value: r.scientific_name, display_name: r.common_name, common_name: r.common_name, scientific_name: r.scientific_name, count: 1 })), camera_counts: { feeder: 2 }, totals: { total: 2, favorites: 0, audio_matched: 0 } });
    if (path.endsWith('/detections') || path.endsWith('/species') || path.endsWith('/events')) return json([]);
    // Storage is measured in the background and polled; the example measurement is complete at once.
    if (path === '/api/cache/measurement') return json({ id: 'docs-measurement', status: 'completed', stats: {
        storage_available: true, cache_clips: true, retention_days: 0, retention_source: 'history',
        snapshot_count: 120, snapshot_size_bytes: 52428800, snapshot_size_mb: 50,
        clip_count: 40, clip_size_bytes: 268435456, clip_size_mb: 256,
        preview_count: 40, preview_size_bytes: 20971520, preview_size_mb: 20,
        archive_favorites: 8, archive_count: 8, archive_durable: 8, archive_failed: 0, archive_pending: 0, archive_size_bytes: 39845888, archive_size_mb: 38,
        total_size_bytes: 341835776, total_size_mb: 326
    } });
    if (path.endsWith('/cache/stats')) return json({ storage_available: true, total_size_mb: 326, snapshot_count: 120, clip_count: 40, favorite_archive: { captures: 8, completed: 8, failed: 0, pending: 0, size_mb: 38 } });
    return json({});
});
const page = await context.newPage();
await page.clock.install({ time: new Date(now) });
page.on('pageerror', error => errors.push(error.message));
async function shot(name, locator) {
    await locator.waitFor({ state: 'visible' });
    await page.evaluate(() => document.fonts.ready);
    await locator.screenshot({ path: `${images}/${name}.png`, animations: 'disabled' });
    captured.push(name); console.log(`Captured ${name}`);
}
// Settings is organised by task in seven sections; a part is opened by its route, as a link would.
async function openSettings(route) {
    await page.goto(`${base}/browser-tests/settings-backfill.html?route=${encodeURIComponent(route)}`);
    await page.locator('[data-settings-content]').waitFor();
    await page.waitForTimeout(350);
}
/**
 * A section's settings, at most 850 px tall, from its top or from the heading `from` names: the part
 * a document shows.
 */
async function shotSection(name, section, from) {
    const content = page.locator(`[data-settings-section="${section}"]`);
    await content.waitFor({ state: 'visible' });
    await page.evaluate(() => document.fonts.ready);
    const box = await content.boundingBox();
    const start = from ? (await content.getByRole('heading', { name: from, exact: true }).first().boundingBox()).y : box.y;
    const height = Math.min(box.y + box.height - start, 850);
    await page.screenshot({ path: `${images}/${name}.png`, clip: { x: box.x, y: start, width: box.width, height }, animations: 'disabled', fullPage: true });
    captured.push(name); console.log(`Captured ${name}`);
}
async function captureGarden() {
    gardenMockEnabled = true;
    await page.setViewportSize({ width: 1280, height: 2400 });
    await openSettings('/settings/beta');
    await page.locator('#garden-section-models-toggle').click();
    await page.locator('[data-garden-model="automatic_check"]').getByText(/Downloaded/).waitFor();
    await shot('settings-garden-cameras', page.locator('[data-garden-beta-settings]'));

    await page.setViewportSize({ width: 1280, height: 960 });
    await page.goto(`${base}/browser-tests/owner-history.html?surface=explorer&garden=1&visitors=garden&review=pending&theme=dark`);
    await page.locator('[data-garden-card="pending"]').first().waitFor();
    await shot('garden-review', page.locator('#app > div:not([data-toast-container])').last());

    await page.goto(`${base}/browser-tests/owner-history.html?surface=explorer&garden=1&visitors=garden&review=confirmed&theme=dark`);
    await page.locator('[data-garden-card="confirmed"]').first().getByRole('button', { name: /^Open Garden capture/ }).click();
    const modal = page.locator('[data-garden-capture-modal]');
    await modal.waitFor({ state: 'visible' });
    await modal.locator('[data-garden-capture-choice]').first().waitFor();
    await page.waitForTimeout(300);
    await shot('garden-record', modal);
}
await mkdir(images, { recursive: true });
try {
    if (gardenOnly) {
        await captureGarden();
    } else {
    await openSettings('/settings/cameras');
    await shot('settings-map', page.locator('[data-settings-navigation]'));
    // Each figure keeps its file name, so the documents that show it need no change.
    for (const [route, name, section, from] of [
        ['/settings/cameras', 'settings-connection', 'cameras'],
        ['/settings/identification', 'settings-detection', 'identification'],
        ['/settings/notifications', 'settings-notifications', 'notifications'],
        // The sign-in and guest access the authentication guide describes.
        ['/settings/access', 'settings-security', 'access', 'Sign-in'],
        ['/settings/storage', 'settings-data', 'storage']
    ]) {
        await openSettings(route);
        await shotSection(name, section, from);
    }
    // BirdNET-Go is in Integrations, with every other external service.
    await openSettings('/settings/integrations');
    await shot('settings-integrations', page.locator('[data-settings-part="birdnet"]'));
    await openSettings('/settings/models');
    // The chosen model's card in the model list, with its memory estimate and location guidance.
    const selectedModel = page.locator('[data-current-model]');
    await selectedModel.evaluate(el => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(100);
    const modelBox = await selectedModel.boundingBox();
    await page.screenshot({ path: `${images}/model-manager-dino.png`, clip: { x: Math.max(0,modelBox.x-12), y: Math.max(0,modelBox.y-12), width: modelBox.width+24, height: modelBox.height+24 }, animations: 'disabled' });
    captured.push('model-manager-dino');
    await page.setViewportSize({ width: 760, height: 1600 });
    // The Photos and video card as Storage & upkeep shows it, with the example storage measurement.
    await openSettings('/settings/storage');
    const media = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Photos and video', exact: true }) }).first();
    await media.getByText('326 MB', { exact: true }).waitFor();
    await shot('settings-media-retention', media);
    if (!settingsOnly) {
    await page.setViewportSize({ width: 1280, height: 960 });
    await page.goto(`${base}/browser-tests/model-eval.html`);
    await page.getByText('Provider check only', { exact: true }).waitFor();
    await shot('model-evaluation-compatibility', page.locator('#app > div').first());

    await page.setViewportSize({ width: 1280, height: 1800 });
    await page.goto(`${base}/browser-tests/support.html`);
    await page.getByRole('link', { name: 'Open Health', exact: true }).click();
    await page.locator('[data-system-health-chart]').waitFor();
    await page.locator('[data-health-captures-list] [data-health-capture]').first().waitFor();
    await page.waitForTimeout(300);
    await shot('settings-health', page.locator('#app > main > div.space-y-6').first());

    const snapshotPanel = page.locator('[data-health-snapshot]');
    await snapshotPanel.locator('[data-health-snapshot-disclosure] > summary').click();
    await snapshotPanel.locator('[data-health-snapshot-generate]').click();
    await snapshotPanel.locator('[data-health-snapshot-generated]').waitFor();
    await snapshotPanel.locator('[data-health-snapshot-json]').waitFor();
    await shot('system-snapshot', snapshotPanel);

    await page.setViewportSize({ width: 1280, height: 960 });
    firstRun = false;
    await page.goto(`${base}/browser-tests/setup-wizard.html`);
    await page.getByRole('button', { name: 'Open setup wizard', exact: true }).click();
    await page.getByRole('listitem').filter({ hasText: 'Model and hardware' }).getByRole('button', { name: 'Review', exact: true }).click();
    await page.getByText('Feeder location', { exact: true }).waitFor();
    await shot('setup-wizard-dino', page.getByRole('dialog'));
    firstRun = true;
    await page.goto(`${base}/browser-tests/setup-wizard.html`);
    await shot('setup-wizard', page.getByRole('dialog'));
    await page.getByRole('button', { name: 'Get started', exact: true }).click();
    await shot('setup-wizard-account', page.getByRole('dialog'));
    await page.evaluate(() => { localStorage.clear(); sessionStorage.clear(); });
    firstRun = false;

    await page.setViewportSize({ width: 1280, height: 960 });
    await page.goto(`${base}/browser-tests/owner-history.html?surface=explorer&theme=dark`);
    await page.locator('[data-explorer-visit="doc-dunnock"]').waitFor();
    await page.evaluate(async () => {
        const { settingsStore } = await import('/src/lib/stores/settings.svelte.ts');
        settingsStore.settings = { ...settingsStore.settings, birdnet_enabled: true };
    });
    await page.locator('[data-explorer-heard-toggle]').click();
    await page.locator('[data-heard-band-card]').waitFor();
    await shot('explorer', page.locator('#app > div').last());
    await shot('explorer-heard-calls', page.locator('[data-heard-band-card]'));
    await page.locator('[data-explorer-visit="doc-dunnock"] [data-visit-captures-toggle]').click();
    await page.locator('[data-visit-capture]').first().waitFor();
    await shot('explorer-captures', page.locator('[data-visit-captures-floating]'));

    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.goto(`${base}/browser-tests/documentation.html`);
    await page.locator('[data-field-log-visit="doc-dunnock"]').waitFor();
    await shot('dashboard-field-log', page.locator('[data-field-log-visit="doc-dunnock"]'));
    // Overview figures include the real app shell, not only the Dashboard page.
    await page.goto(base);
    await page.locator('[data-field-log-visit="doc-dunnock"]').waitFor();
    const sidebar = page.locator('aside').filter({ has: page.locator('nav') });
    await sidebar.getByRole('button', { name: 'Explorer', exact: true }).waitFor();
    await sidebar.locator('[data-sidebar-account]').waitFor();
    const sidebarBox = await sidebar.boundingBox();
    if (!sidebarBox || sidebarBox.x < 0 || sidebarBox.y < 0
        || sidebarBox.width < 200 || sidebarBox.x + sidebarBox.width > 1920
        || sidebarBox.y + sidebarBox.height > 1080) {
        throw new Error('Dashboard overview must include the complete expanded sidebar');
    }
    await shot('dashboard', page.locator('body'));
    await page.setViewportSize({ width: 390, height: 1000 });
    await page.getByRole('button', { name: 'Menu', exact: true }).waitFor();
    await page.screenshot({ path: `${images}/dashboard-mobile.png`, animations: 'disabled' });
    captured.push('dashboard-mobile');

    await page.setViewportSize({ width: 1280, height: 960 });
    await page.goto(`${base}/browser-tests/documentation.html?surface=manual`);
    await shot('add-observation', page.locator('#app'));
    await page.setViewportSize({ width: 1280, height: 1800 });
    await page.goto(`${base}/browser-tests/species-charts.html`);
    await page.getByText('Dunnock', { exact: true }).first().waitFor();
    await page.locator('canvas').last().scrollIntoViewIfNeeded();
    await page.waitForTimeout(800);
    await shot('leaderboard', page.locator('#app'));
    await page.setViewportSize({ width: 1360, height: 1400 });
    await page.goto(`${base}/browser-tests/audio-charts.html`);
    await page.locator('[data-audio-history-analytics]').waitFor();
    await page.waitForTimeout(500);
    await shot('audio-history', page.locator('#app'));

    await page.setViewportSize({ width: 1280, height: 960 });
    await page.goto(`${base}/browser-tests/review-media.html?surface=record&queue=dunnock&theme=dark`);
    await page.getByRole('dialog').waitFor();
    await page.waitForTimeout(500);
    await shot('detection-detail', page.getByRole('dialog'));

    await page.setViewportSize({ width: 1280, height: 1200 });
    await page.locator('[data-capture-diagnostic-trigger]').click();
    const diagnosticModal = page.locator('[data-capture-diagnostic-modal]');
    await diagnosticModal.waitFor({ state: 'visible' });
    await diagnosticModal.locator('[data-diagnostic-step]').first().waitFor();
    await page.waitForTimeout(300);
    await shot('capture-diagnostic-log', diagnosticModal);
    await page.setViewportSize({ width: 1280, height: 960 });

    await page.goto(`${base}/browser-tests/review-media.html?surface=queue&queue=dunnock&theme=dark`);
    await page.getByRole('dialog').waitFor();
    await page.waitForTimeout(500);
    await page.getByRole('button', { name: /European Robin.*Identify/ }).waitFor();
    await shot('detection-photo-review', page.getByRole('dialog'));

    await captureGarden();
    }
    }
    if (errors.length) throw new Error(`Browser errors: ${errors.join('; ')}`);
    console.log(JSON.stringify({ captured, pageErrors: errors }, null, 2));
} finally { await browser.close(); }
