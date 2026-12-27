import { test, expect, type Page } from '@playwright/test';
import { openMoreOptions } from './settings-page-mock';

// The compatibility check can move classification onto a newly validated
// accelerator. The Models tab must then show the provider the workers
// actually run on, read back from the backend, without reloading the settings
// form and discarding edits the owner has not saved.
const cpuStatus = {
    loaded: true, error: null, labels_count: 1000, enabled: true,
    active_model_id: 'dinov2_location', image_execution_mode: 'subprocess',
    runtime_source: 'worker', selected_provider: 'auto',
    active_provider: 'cpu', inference_backend: 'onnxruntime',
    host_available_providers: ['cpu', 'intel_npu'], available_providers: ['cpu', 'intel_npu'],
    intel_npu_available: true,
    host_device_eligibility: { verified_providers: ['cpu'] }
};
const npuStatus = {
    ...cpuStatus,
    active_provider: 'intel_npu', inference_backend: 'openvino',
    host_device_eligibility: { verified_providers: ['cpu', 'intel_npu'] }
};
const matrix = {
    run_id: 'compat-1', generated_at: '2026-10-10T16:49:09Z',
    providers: ['cpu', 'intel_npu'], devices: ['cpu', 'intel_npu'], image_count: 24,
    models: {
        dinov2_location: {
            baseline_provider: 'cpu', best_provider: 'intel_npu',
            providers: {
                cpu: { compiles: true, ok: true, baseline: true, images_evaluated: 24 },
                intel_npu: { compiles: true, ok: true, finite: true, matches_cpu: true, images_compared: 24, latency_ms: 120.4 }
            }
        }
    }
};

async function selectSettingsSection(page: Page, name: 'Cameras & connection' | 'Identifying birds') {
    const mobileNavigation = page.getByRole('combobox', { name: 'Settings section', exact: true });
    await expect(mobileNavigation.or(page.getByRole('link', { name: 'Identifying birds', exact: true }))).toBeVisible();
    if (await mobileNavigation.isVisible()) {
        await mobileNavigation.selectOption({ label: name });
    } else {
        await page.getByRole('link', { name, exact: true }).click();
    }
    if (name !== 'Identifying birds') return;
    // Hardware is under the section's More options: the provider on its surface, the runtime report folded inside it.
    await openMoreOptions(page);
    await expect(page.getByRole('heading', { name: 'Hardware', exact: true })).toBeVisible();
}

async function openDetectionWithCompatibilityRun(
    page: Page,
    statusAfterRun: () => { status: number; json: unknown },
    savedProvider = 'auto'
) {
    const counters = {
        settingsReads: 0, statusReadsAfterRun: 0, runFinished: false,
        savedProvider, recordingDelay: 12, imageSource: 'frigate_snapshot', saves: [] as Record<string, unknown>[]
    };
    let runListReads = 0;
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ body: '' }));
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route(url => url.pathname === '/health' || url.pathname.startsWith('/api/'), route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path === '/api/settings' && request.method() === 'POST') {
            const body = request.postDataJSON() as Record<string, unknown>;
            counters.saves.push(body);
            if (typeof body.inference_provider === 'string') counters.savedProvider = body.inference_provider;
            if (typeof body.recording_frame_delay_seconds === 'number') counters.recordingDelay = body.recording_frame_delay_seconds;
            if (typeof body.classification_image_source === 'string') counters.imageSource = body.classification_image_source;
            return route.fulfill({ json: { status: 'updated' } });
        }
        if (path === '/api/settings') {
            counters.settingsReads++;
            return route.fulfill({ json: {
                frigate_url: 'http://frigate:5000', mqtt_server: 'mqtt', mqtt_port: 1883,
                mqtt_auth: false, classification_threshold: 0.6, inference_provider: counters.savedProvider,
                recording_frame_delay_seconds: counters.recordingDelay, classification_image_source: counters.imageSource
            } });
        }
        if (path === '/api/classifier/status') {
            // Like the backend, the status reports the saved preference as selected_provider.
            const selected = { selected_provider: counters.savedProvider };
            if (!counters.runFinished) return route.fulfill({ json: { ...cpuStatus, ...selected } });
            counters.statusReadsAfterRun++;
            const reply = statusAfterRun();
            if (reply.status !== 200) return route.fulfill({ status: reply.status, json: reply.json });
            return route.fulfill({ json: { ...(reply.json as object), ...selected } });
        }
        if (path === '/api/diagnostics/model-eval/runs' && request.method() === 'POST') {
            return route.fulfill({ json: { run_id: 'compat-1' } });
        }
        if (path === '/api/diagnostics/model-eval/runs') {
            runListReads++;
            if (runListReads === 1) {
                return route.fulfill({ json: { active: { run_id: 'compat-1', phase: 'device_sweep', started_at: '2026-10-10T16:39:45Z', progress: { done: 1, total: 2, label: 'dinov2_location' } }, runs: [] } });
            }
            counters.runFinished = true;
            return route.fulfill({ json: { active: null, runs: [{ run_id: 'compat-1', status: 'completed' }] } });
        }
        if (path.endsWith('/compat-1/device_matrix.json')) return route.fulfill({ json: matrix });
        if (path === '/api/models/installed' || path === '/api/models/available') return route.fulfill({ json: [] });
        if (path.endsWith('/audio/sources')) return route.fulfill({ json: [] });
        if (path.endsWith('/frigate/config')) return route.fulfill({ json: { cameras: {} } });
        if (path.endsWith('/backfill/status')) return route.fulfill({ json: null });
        return route.fulfill({ json: {} });
    });
    await page.goto('/browser-tests/settings-backfill.html');
    await selectSettingsSection(page, 'Identifying birds');
    return counters;
}

/** A status push carrying a new model revision, as the live stream delivers one in the app. */
async function pushModelRevision(page: Page, revision: string) {
    await page.evaluate((modelRevision) => {
        const store = (window as unknown as { __systemStatus: { ingest(snapshot: unknown): void; snapshot: { revision: number } | null } }).__systemStatus;
        store.ingest({
            revision: (store.snapshot?.revision ?? 0) + 1,
            generated_at: new Date().toISOString(),
            startup_instance_id: 'fixture',
            version: 'fixture',
            overall: { state: 'ok', cause: 'ok', subsystem: null },
            subsystems: [],
            jobs_summary: { running: 0, queued: 0, progress: null },
            jobs: { captured_at: new Date().toISOString(), items: [], lanes: [] },
            analysis: { pending: 0, active: 0, circuit_open: false },
            model: { state: 'ok', cause: 'ready', revision: modelRevision },
            connections: {
                mqtt: { state: 'connected', server: 'mqtt', port: 1883 },
                frigate: { state: 'reachable', url: 'http://frigate:5000' },
                generated_at: new Date().toISOString()
            },
            diagnostics_revision: 0,
            incident_revision: 'fixture',
            health_revision: 'fixture'
        });
    }, revision);
}

// The status line at the top of Models names the device the workers report.
function runtimeCell(page: Page) {
    return page.locator('[data-identification-status]');
}

test('the live runtime is re-read after a compatibility check without losing unsaved edits', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }));
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await expect(slider).toHaveValue('auto');
    await slider.selectOption('eu');
    await expect(runtimeCell(page)).toContainText(' on CPU');
    const settingsReadsBeforeRun = counters.settingsReads;

    await page.getByRole('button', { name: 'Check devices for every installed model', exact: true }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('All devices match the CPU baseline.', { timeout: 15_000 });
    await expect.poll(() => counters.statusReadsAfterRun).toBeGreaterThan(0);
    await expect(runtimeCell(page)).toContainText(' on Intel NPU');
    await expect(runtimeCell(page)).not.toContainText(' on CPU');

    await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
    await expect(slider).toHaveValue('eu');
    expect(counters.settingsReads).toBe(settingsReadsBeforeRun);
    expect(errors).toEqual([]);
});

test('a failed runtime refresh is said in words rather than leaving the old provider unexplained', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 503, json: { detail: 'Classifier unavailable' } }));
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await slider.selectOption('eu');
    await page.getByRole('button', { name: 'Check devices for every installed model', exact: true }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('All devices match the CPU baseline.', { timeout: 15_000 });
    await expect.poll(() => counters.statusReadsAfterRun).toBeGreaterThan(0);
    await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
    await expect(page.getByRole('alert').filter({ hasText: 'could not read the runtime' })).toBeVisible();
    await expect(runtimeCell(page)).not.toContainText('Intel NPU');
    await expect(slider).toHaveValue('eu');
});

test('a recommendation does not replace the provider reported by the worker', async ({ page }) => {
    await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: cpuStatus }));
    await page.getByRole('button', { name: 'Check devices for every installed model', exact: true }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText('All devices match the CPU baseline.', { timeout: 15_000 });
    await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
    await expect(runtimeCell(page)).toContainText(' on CPU');
    await expect(runtimeCell(page)).not.toContainText('Intel NPU');
});

test('refreshing Models reads the runtime without reloading unsaved settings', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }));
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await slider.selectOption('eu');
    const settingsReads = counters.settingsReads;
    counters.runFinished = true;
    await page.getByRole('button', { name: 'Refresh', exact: true }).last().click();
    await expect(runtimeCell(page)).toContainText(' on Intel NPU', { timeout: 3_000 });
    await expect(slider).toHaveValue('eu');
    expect(counters.settingsReads).toBe(settingsReads);
});

test('a runtime change after returning to Models refreshes without another check', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }));
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await slider.selectOption('eu');
    await page.getByRole('link', { name: 'Cameras & connection', exact: true }).click();
    await page.getByRole('link', { name: 'Identifying birds', exact: true }).click();
    await expect(runtimeCell(page)).toContainText(' on CPU');
    const settingsReads = counters.settingsReads;
    counters.runFinished = true;
    // The server announces a runtime change as a new model revision in the pushed status.
    await pushModelRevision(page, 'after-reload');
    await expect(runtimeCell(page)).toContainText(' on Intel NPU', { timeout: 5_000 });
    await expect(slider).toHaveValue('eu');
    expect(counters.settingsReads).toBe(settingsReads);
});

// Activating a model saves that model's recommended provider on the server.
// The open form must adopt it unless the owner has already picked another one,
// or the next unrelated save writes the old provider back.
async function refreshRuntimeFromModels(
    page: Page,
    counters: { runFinished: boolean; savedProvider: string },
    serverProvider: string
) {
    counters.savedProvider = serverProvider;
    counters.runFinished = true;
    await page.getByRole('button', { name: 'Refresh', exact: true }).last().click();
    await expect(runtimeCell(page)).toContainText(' on Intel NPU', { timeout: 3_000 });
}

async function applySettings(page: Page, counters: { saves: Record<string, unknown>[] }) {
    await page.getByRole('button', { name: 'Save changes', exact: true }).click();
    await expect.poll(() => counters.saves.length).toBe(1);
    return counters.saves[0];
}

test('a provider saved on the server replaces the loaded one in the form, and the next save leaves it alone', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }), 'cpu');
    const provider = page.locator('#inference-provider');
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await expect(provider).toHaveValue('cpu');
    await slider.selectOption('eu');
    const settingsReads = counters.settingsReads;

    await refreshRuntimeFromModels(page, counters, 'intel_npu');
    await expect(provider).toHaveValue('intel_npu');
    await expect(slider).toHaveValue('eu');
    expect(counters.settingsReads).toBe(settingsReads);

    const saved = await applySettings(page, counters);
    expect(saved).toEqual({ bird_model_region_override: 'eu' });
    await expect(provider).toHaveValue('intel_npu');
});

test('setting the provider back after the server changed it saves that choice', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }), 'cpu');
    const provider = page.locator('#inference-provider');
    await expect(provider).toHaveValue('cpu');

    await refreshRuntimeFromModels(page, counters, 'intel_npu');
    await expect(provider).toHaveValue('intel_npu');
    await provider.selectOption('cpu');

    expect(await applySettings(page, counters)).toEqual({ inference_provider: 'cpu' });
});

for (const { loaded, chosen } of [{ loaded: 'cpu', chosen: 'auto' }, { loaded: 'auto', chosen: 'cpu' }]) {
    test(`an unsaved ${chosen} choice survives a server provider change from ${loaded}`, async ({ page }) => {
        const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }), loaded);
        const provider = page.locator('#inference-provider');
        await expect(provider).toHaveValue(loaded);
        await provider.selectOption(chosen);

        await refreshRuntimeFromModels(page, counters, 'intel_npu');
        await expect(provider).toHaveValue(chosen);

        const saved = await applySettings(page, counters);
        expect(saved.inference_provider).toBe(chosen);
    });
}

// A legacy stored value is left out of saves while the form shows its Auto
// fallback. Once the server reports a real provider, that becomes the saved
// baseline, so choosing Auto afterwards is an explicit change that is sent.
test('Auto chosen after a legacy provider was replaced on the server is saved', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }), 'rocm');
    const provider = page.locator('#inference-provider');
    await expect(provider).toHaveValue('auto');

    await refreshRuntimeFromModels(page, counters, 'intel_npu');
    await expect(provider).toHaveValue('intel_npu');
    await provider.selectOption('auto');

    const saved = await applySettings(page, counters);
    expect(saved.inference_provider).toBe('auto');
});

test('an Auto preference stays Auto while the worker runs on the NPU', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: npuStatus }), 'auto');
    const provider = page.locator('#inference-provider');
    // An unsaved edit on the same tab, which a runtime refresh must not undo.
    const slider = page.locator('#bird-model-region-override');
    await slider.selectOption('eu');

    await refreshRuntimeFromModels(page, counters, 'auto');
    await expect(provider).toHaveValue('auto');

    const saved = await applySettings(page, counters);
    expect(saved).toEqual({ bird_model_region_override: 'eu' });
    await expect(provider).toHaveValue('auto');
});

test('the recording delay survives navigation and saves with its selected source', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: cpuStatus }));
    await selectSettingsSection(page, 'Cameras & connection');
    await expect(page.locator('#recording-frame-delay')).toHaveCount(0);
    await openMoreOptions(page);
    await page.locator('#classification-image-source').selectOption('recording_snapshot');
    const input = page.getByRole('spinbutton', { name: 'Initial identification delay (seconds)' });
    await expect(input).toHaveValue('12');
    await input.fill('45');
    await selectSettingsSection(page, 'Identifying birds');
    await selectSettingsSection(page, 'Cameras & connection');
    await expect(input).toHaveValue('45');
    const saved = await applySettings(page, counters);
    expect(saved.recording_frame_delay_seconds).toBe(45);
    expect(saved.classification_image_source).toBe('recording_snapshot');
    await expect(input).toHaveValue('45');
    expect(await input.evaluate(element => (element as HTMLInputElement).validity.valid)).toBe(true);
    await page.addStyleTag({ content: 'html{font-size:200%!important}' });
    await input.scrollIntoViewIfNeeded();
    expect(await input.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    expect(await input.evaluate(element => element.getBoundingClientRect().width <= window.innerWidth)).toBe(true);
});

test('an empty recording delay is explained without sending a settings write', async ({ page }) => {
    const counters = await openDetectionWithCompatibilityRun(page, () => ({ status: 200, json: cpuStatus }));
    await selectSettingsSection(page, 'Cameras & connection');
    await openMoreOptions(page);
    await page.locator('#classification-image-source').selectOption('recording_snapshot');
    await page.locator('#recording-frame-delay').fill('');
    await page.getByRole('button', { name: 'Save changes', exact: true }).click();
    await expect(page.locator('#recording-frame-delay')).toHaveAttribute('aria-invalid', 'true');
    await expect(page.locator('[data-field-error="recording_frame_delay_seconds"]')).toHaveText('Enter a value from 1 to 120.');
    expect(counters.saves).toEqual([]);
});
