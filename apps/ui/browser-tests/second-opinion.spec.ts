import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { openSettings, saveBar, saveButton } from './settings-page-mock';

const INSTALLED_MODELS = [
    {
        id: 'small_birds',
        path: '/data/models/small_birds/eu/model.onnx',
        labels_path: '/data/models/small_birds/eu/labels.txt',
        is_active: true,
        ready: true,
        validated: true,
        metadata: {
            id: 'small_birds',
            name: 'Small Birds',
            description: 'Regional birds-only small model.',
            architecture: 'MobileNetV4',
            file_size_mb: 122.7,
            accuracy_tier: 'High',
            inference_speed: 'Medium',
            runtime: 'onnx',
            download_url: '',
            labels_url: '',
            input_size: 384,
            artifact_kind: 'classifier',
            tier: 'small',
            taxonomy_scope: 'birds_only',
            recommended_for: 'Regional birds'
        }
    },
    {
        id: 'convnext_large_inat21',
        path: '/data/models/convnext_large_inat21/model.onnx',
        labels_path: '/data/models/convnext_large_inat21/labels.txt',
        is_active: false,
        ready: true,
        validated: true,
        metadata: {
            id: 'convnext_large_inat21',
            name: 'ConvNeXt Large (High Accuracy)',
            description: 'Broad wildlife classifier.',
            architecture: 'ConvNeXt-Large',
            file_size_mb: 760,
            accuracy_tier: 'Very High',
            inference_speed: 'Slow',
            runtime: 'onnx',
            download_url: '',
            labels_url: '',
            input_size: 384,
            artifact_kind: 'classifier',
            tier: 'large',
            taxonomy_scope: 'wildlife_wide',
            recommended_for: 'Broad wildlife'
        }
    }
];

test('Settings → Identifying birds selects and saves a second-opinion model excluding the active model', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const harness = await openSettings(
        page,
        { secondary_model_id: null, active_model_id: 'small_birds' },
        {
            route: '/settings/models',
            respond: (path) => {
                if (path === '/api/models/installed') return { json: INSTALLED_MODELS };
                if (path === '/api/models/available') return { json: INSTALLED_MODELS.map((m) => m.metadata) };
                if (path === '/api/models/activity') return { json: { activity: {} } };
                if (path === '/api/classifier/status') {
                    return {
                        json: {
                            loaded: true,
                            active_model_id: 'small_birds',
                            effective_model_id: 'small_birds',
                            effective_model_name: 'Small Birds',
                            active_model_installed: true,
                            active_provider: 'cpu',
                            runtime_source: 'worker',
                            labels_count: 707
                        }
                    };
                }
                return undefined;
            }
        }
    );

    const select = page.locator('#secondary-model-id');
    await expect(select).toBeVisible({ timeout: 15_000 });
    await expect(select).toHaveValue('');

    // Active model is excluded; the second installed model is offered with its consistent label.
    const optionValues = await select.locator('option').evaluateAll((nodes) =>
        nodes.map((node) => (node as HTMLOptionElement).value)
    );
    expect(optionValues).toEqual(['', 'convnext_large_inat21']);

    await select.selectOption('convnext_large_inat21');
    const unloadSelect = page.locator('#secondary-model-idle-unload');
    await expect(unloadSelect).toBeVisible();
    await expect(unloadSelect).toHaveValue('90');
    await unloadSelect.selectOption('3600');
    await expect(page.locator('[data-second-opinion-selected-summary]')).toContainText('1 hour');
    await unloadSelect.selectOption('-1');
    await expect(page.locator('[data-second-opinion-unload-note]')).toBeVisible();

    await expect(saveBar(page)).toBeVisible();
    await saveButton(page).click();

    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].secondary_model_id).toBe('convnext_large_inat21');
    expect(harness.writes[0].secondary_model_idle_unload_seconds).toBe(-1);
    await expect(saveBar(page)).toHaveCount(0);
});

test('Activating the configured second-opinion model clears it cleanly without dirtying Settings or failing subsequent saves', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    let activeModelId = 'small_birds';
    let harnessRef: Awaited<ReturnType<typeof openSettings>> | undefined;

    const harness = await openSettings(
        page,
        {
            secondary_model_id: 'convnext_large_inat21',
            active_model_id: 'small_birds',
            bird_model_region_override: 'auto'
        },
        {
            route: '/settings/models',
            refuseWrite: (payload) => {
                if (payload.secondary_model_id && payload.secondary_model_id === activeModelId) {
                    return {
                        status: 422,
                        json: {
                            detail: 'The second-opinion model must be different from your active identification model.'
                        }
                    };
                }
                return undefined;
            },
            respond: (path, method) => {
                if (path === '/api/models/convnext_large_inat21/activate' && method === 'POST') {
                    activeModelId = 'convnext_large_inat21';
                    harnessRef?.changeSaved({
                        active_model_id: 'convnext_large_inat21',
                        secondary_model_id: null
                    });
                    return { json: { status: 'success', message: 'Model convnext_large_inat21 activated' } };
                }
                if (path === '/api/models/installed') {
                    return {
                        json: INSTALLED_MODELS.map((model) => ({
                            ...model,
                            is_active: model.id === activeModelId
                        }))
                    };
                }
                if (path === '/api/models/available') return { json: INSTALLED_MODELS.map((m) => m.metadata) };
                if (path === '/api/models/activity') return { json: { activity: {} } };
                if (path === '/api/classifier/status') {
                    return {
                        json: {
                            loaded: true,
                            active_model_id: activeModelId,
                            effective_model_id: activeModelId,
                            effective_model_name: activeModelId === 'small_birds' ? 'Small Birds' : 'ConvNeXt Large (High Accuracy)',
                            active_model_installed: true,
                            active_provider: 'cpu',
                            selected_provider: 'auto',
                            runtime_source: 'worker',
                            labels_count: 707
                        }
                    };
                }
                return undefined;
            }
        }
    );
    harnessRef = harness;

    const select = page.locator('#secondary-model-id');
    await expect(select).toBeVisible({ timeout: 15_000 });
    await expect(select).toHaveValue('convnext_large_inat21');
    await expect(saveBar(page)).toHaveCount(0);

    // Open the catalogue disclosure and activate the model that is currently configured for second opinions.
    await page.locator('[data-model-catalogue-toggle]').click();
    await page.getByRole('button', { name: /Birds and wildlife, high accuracy/i }).click();
    await page.getByRole('button', { name: 'Activate', exact: true }).click();

    // The form must adopt the server-cleared secondary_model_id without becoming dirty or showing a stale warning.
    await expect(select).toHaveValue('');
    await expect(page.locator('#secondary-model-id-note')).toHaveCount(0);
    await expect(saveBar(page)).toHaveCount(0);

    // Saving an unrelated setting must send secondary_model_id: null and succeed (not 422).
    await page.locator('#bird-model-region-override').selectOption('eu');
    await expect(saveBar(page)).toBeVisible();
    await saveButton(page).click();

    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].secondary_model_id).toBeNull();
    expect(harness.writes[0].bird_model_region_override).toBe('eu');
    await expect(saveBar(page)).toHaveCount(0);
});

test('Settings disables second-opinion selection when only one model is installed, downloads a second model with progress, and deletes it cleanly', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const ROPE_MODEL = {
        id: 'rope_vit_b14_inat21',
        name: 'RoPE ViT-B14 (Medium Accuracy)',
        description: 'Balanced wildlife classifier.',
        architecture: 'RoPE-ViT-B14',
        file_size_mb: 340,
        accuracy_tier: 'High',
        inference_speed: 'Medium',
        runtime: 'onnx',
        download_url: '',
        labels_url: '',
        input_size: 224,
        artifact_kind: 'classifier',
        tier: 'medium',
        taxonomy_scope: 'wildlife_wide',
        recommended_for: 'Balanced wildlife',
        sort_order: 2
    };
    let installedList = [INSTALLED_MODELS[0]];
    let downloadPolls = 0;
    let downloadStarted = false;
    let deletedModelId: string | null = null;
    let harnessRef: Awaited<ReturnType<typeof openSettings>> | undefined;

    const harness = await openSettings(
        page,
        { secondary_model_id: null, active_model_id: 'small_birds' },
        {
            route: '/settings/models',
            respond: (path, method) => {
                if (path === '/api/models/installed') return { json: installedList };
                if (path === '/api/models/available') {
                    return { json: [INSTALLED_MODELS[0].metadata, ROPE_MODEL] };
                }
                if (path === '/api/models/activity') return { json: { activity: {} } };
                if (path === '/api/models/rope_vit_b14_inat21/download' && method === 'POST') {
                    downloadStarted = true;
                    return { json: { status: 'pending', message: 'Download started' } };
                }
                if (path === '/api/models/download-status/rope_vit_b14_inat21') {
                    downloadPolls += 1;
                    if (downloadPolls === 1) {
                        return {
                            json: {
                                model_id: 'rope_vit_b14_inat21',
                                status: 'downloading',
                                progress: 45
                            }
                        };
                    }
                    installedList = [
                        INSTALLED_MODELS[0],
                        {
                            id: 'rope_vit_b14_inat21',
                            path: '/data/models/rope_vit_b14_inat21/model.onnx',
                            labels_path: '/data/models/rope_vit_b14_inat21/labels.txt',
                            is_active: false,
                            ready: true,
                            validated: false,
                            metadata: ROPE_MODEL
                        }
                    ];
                    return {
                        json: {
                            model_id: 'rope_vit_b14_inat21',
                            status: 'completed',
                            progress: 100
                        }
                    };
                }
                if (path === '/api/models/rope_vit_b14_inat21' && method === 'DELETE') {
                    deletedModelId = 'rope_vit_b14_inat21';
                    installedList = [INSTALLED_MODELS[0]];
                    harnessRef?.changeSaved({ secondary_model_id: null });
                    return {
                        json: {
                            status: 'deleted',
                            message: 'Deleted rope_vit_b14_inat21.',
                            bytes_freed: 356_000_000
                        }
                    };
                }
                if (path === '/api/classifier/status') {
                    return {
                        json: {
                            loaded: true,
                            active_model_id: 'small_birds',
                            effective_model_id: 'small_birds',
                            effective_model_name: 'Small Birds',
                            active_model_installed: true,
                            active_provider: 'cpu',
                            runtime_source: 'worker',
                            labels_count: 707
                        }
                    };
                }
                return undefined;
            }
        }
    );
    harnessRef = harness;

    // With only the active model installed, the selector is disabled and the inline downloader is open.
    const select = page.locator('#secondary-model-id');
    await expect(select).toBeVisible({ timeout: 15_000 });
    await expect(select).toBeDisabled();
    await expect(page.locator('[data-second-opinion-download-select]')).toBeVisible();
    await expect(page.locator('[data-second-opinion-download-select]')).toContainText('RoPE ViT-B14');

    // Start download for second opinion; progress bar appears and active model is never switched.
    await page.locator('[data-second-opinion-download-button]').click();
    await expect.poll(() => downloadStarted).toBe(true);
    await expect(page.locator('[data-second-opinion-download-progress]')).toBeVisible();

    const settingsAxe = await new AxeBuilder({ page }).include('[data-second-opinion-setting]').analyze();
    expect(settingsAxe.violations).toEqual([]);

    // Once complete, the selector enables and auto-selects RoPE ViT-B14 ready for Save.
    await expect(select).toBeEnabled({ timeout: 10_000 });
    await expect(select).toHaveValue('rope_vit_b14_inat21');
    await expect(page.locator('[data-second-opinion-download-ready]')).toContainText('RoPE ViT-B14');
    await expect(page.locator('[data-second-opinion-selected-card]')).toContainText('RoPE ViT-B14');

    await saveButton(page).click();
    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].secondary_model_id).toBe('rope_vit_b14_inat21');
    await expect(saveBar(page)).toHaveCount(0);
    // Saving must clear the "Save changes to enable second opinions" download-ready banner.
    await expect(page.locator('[data-second-opinion-download-ready]')).toHaveCount(0);

    // Deleting the selected second-opinion model removes it and disables the selector again.
    await page.locator('[data-second-opinion-delete]').click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete files' }).click();
    await expect.poll(() => deletedModelId).toBe('rope_vit_b14_inat21');
    await expect(select).toBeDisabled();
    await expect(saveBar(page)).toHaveCount(0);

    // Re-downloading and refreshing must not silently wipe the newly auto-selected draft.
    downloadPolls = 0;
    await page.locator('[data-second-opinion-download-button]').click();
    await expect(select).toBeEnabled({ timeout: 10_000 });
    await expect(select).toHaveValue('rope_vit_b14_inat21');
    await page.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(select).toHaveValue('rope_vit_b14_inat21');
    await expect(saveBar(page)).toBeVisible();
});

test('Record second-opinion flow shows real model name, staged progress, Cancel, side-by-side comparison, and one-click apply', async ({ page }) => {
    const patchPayloads: Array<Record<string, unknown>> = [];
    let requestCount = 0;
    let releaseFirstRequest!: () => void;
    const firstRequestGate = new Promise<void>((resolve) => {
        releaseFirstRequest = resolve;
    });
    let releaseSecondRequest!: () => void;
    const secondRequestGate = new Promise<void>((resolve) => {
        releaseSecondRequest = resolve;
    });

    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;

        if (path === '/api/events/record-layout-long/second-opinion' && request.method() === 'POST') {
            requestCount += 1;
            const currentCall = requestCount;
            if (currentCall === 1) {
                await firstRequestGate;
                return route.abort();
            }
            await secondRequestGate;
            const ndjson = [
                JSON.stringify({ type: 'stage', stage: 'preparing' }),
                JSON.stringify({ type: 'stage', stage: 'loading_model', warm: false }),
                JSON.stringify({ type: 'stage', stage: 'classifying', warm: false }),
                JSON.stringify({ type: 'stage', stage: 'comparing' }),
                JSON.stringify({
                    type: 'result',
                    data: {
                        event_id: 'record-layout-long',
                        model_id: 'convnext_large_inat21',
                        model_name: 'ConvNeXt Large (High Accuracy)',
                        runtime: 'onnxruntime',
                        provider: 'intel_npu',
                        latency_ms: 4200,
                        cold_start: true,
                        agrees: false,
                        current_species: 'Eurasian Magpie',
                        candidates: [
                            {
                                label: 'Corvus corone',
                                display_name: 'Carrion Crow',
                                scientific_name: 'Corvus corone',
                                common_name: 'Carrion Crow',
                                taxa_id: 8001,
                                score: 0.93
                            },
                            {
                                label: 'Pica pica',
                                display_name: 'Eurasian Magpie',
                                scientific_name: 'Pica pica',
                                common_name: 'Eurasian Magpie',
                                taxa_id: 8002,
                                score: 0.05
                            }
                        ]
                    }
                })
            ].join('\n') + '\n';
            return route.fulfill({
                status: 200,
                contentType: 'application/x-ndjson',
                body: ndjson
            });
        }

        if (path === '/api/events/record-layout-long' && request.method() === 'PATCH') {
            patchPayloads.push(request.postDataJSON() as Record<string, unknown>);
            return route.fulfill({
                json: {
                    status: 'updated',
                    event_id: 'record-layout-long',
                    old_species: 'Eurasian Magpie',
                    new_species: 'Carrion Crow',
                    category_name: 'Carrion Crow',
                    scientific_name: 'Corvus corone',
                    common_name: 'Carrion Crow',
                    taxa_id: 8001,
                    manual_tagged: true
                }
            });
        }

        if (path.endsWith('/snapshot/candidates')) {
            return route.fulfill({ json: { candidates: [], birds: [], current_source: 'frigate_snapshot' } });
        }
        if (path.endsWith('/snapshot/status')) {
            return route.fulfill({ json: { available: true, high_quality_bird_crop_enabled: false, source: 'frigate_snapshot' } });
        }
        if (request.resourceType() === 'image' || /\.(?:jpg|jpeg|png|webp)$/.test(path)) {
            return route.fulfill({
                contentType: 'image/svg+xml',
                body: '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600"><rect width="600" height="600" fill="#6ea83a"/></svg>'
            });
        }
        if (path === '/api/taxonomy/lineage') return route.fulfill({ json: { lineage: [] } });
        return route.fulfill({ json: {} });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/browser-tests/record-layout.html?secondaryModel=convnext_large_inat21');

    // Button uses the real model short name, never the Settings purpose phrase.
    const trigger = page.locator('[data-second-opinion-trigger]');
    await expect(trigger).toBeVisible({ timeout: 15_000 });
    await expect(trigger).toContainText('Check with ConvNeXt Large');
    await expect(trigger).not.toContainText('Birds and wildlife');

    // Pressing Check transforms the slot into the progress card; Cancel returns cleanly to idle.
    await trigger.click();
    const loadingPanel = page.locator('[data-second-opinion-loading]');
    await expect(loadingPanel).toBeVisible();
    await expect(loadingPanel).toContainText('ConvNeXt Large');
    await expect(loadingPanel.getByRole('progressbar')).toBeVisible();

    const loadingAxe = await new AxeBuilder({ page }).include('[data-second-opinion-section]').analyze();
    expect(loadingAxe.violations).toEqual([]);

    await loadingPanel.locator('[data-second-opinion-cancel]').click();
    releaseFirstRequest();
    await expect(trigger).toBeVisible();

    // Run again and let the NDJSON stream finish into the side-by-side comparison card.
    await trigger.click();
    await expect(loadingPanel).toBeVisible();
    releaseSecondRequest();

    const resultPanel = page.locator('[data-second-opinion-result="differs"]');
    await expect(resultPanel).toBeVisible();
    await expect(resultPanel.locator('[data-status-chip="info"]')).toContainText('ConvNeXt Large suggests a different species');
    await expect(resultPanel.locator('[data-second-opinion-comparison]')).toContainText('Current record');
    await expect(resultPanel.locator('[data-second-opinion-comparison]')).toContainText('Eurasian Magpie');
    await expect(resultPanel.locator('[data-second-opinion-comparison]')).toContainText('Carrion Crow');
    await expect(resultPanel).toContainText('Loaded and checked in 4.2');
    await expect(resultPanel).toContainText('Intel NPU');
    await expect(resultPanel.locator('[data-second-opinion-candidate="Corvus corone"]')).toContainText('Carrion Crow');
    await expect(resultPanel.locator('[data-second-opinion-candidate="Corvus corone"]')).toContainText('93%');

    const resultAxeLight = await new AxeBuilder({ page }).include('[data-second-opinion-section]').analyze();
    expect(resultAxeLight.violations).toEqual([]);

    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
    await page.evaluate(() => document.documentElement.classList.add('dark'));
    const resultAxeDark = await new AxeBuilder({ page }).include('[data-second-opinion-section]').analyze();
    expect(resultAxeDark.violations).toEqual([]);

    // Only the non-matching candidate offers a one-click Use button.
    const useButton = resultPanel.locator('[data-second-opinion-use="Corvus corone"]');
    await expect(useButton).toBeVisible();
    await expect(useButton).toContainText('Use Carrion Crow');
    await expect(resultPanel.locator('[data-second-opinion-use="Pica pica"]')).toHaveCount(0);

    await useButton.click();

    await expect.poll(() => patchPayloads.length).toBe(1);
    expect(patchPayloads[0].display_name).toBe('Corvus corone');
    await expect(page.getByRole('heading', { name: 'Carrion Crow', exact: true })).toBeVisible();
    // Once applied, the top candidate now matches the record and Current record honestly reflects the owner's choice.
    const agreedPanel = page.locator('[data-second-opinion-result="agrees"]');
    await expect(agreedPanel).toBeVisible();
    const currentRecordCard = agreedPanel.locator('[data-second-opinion-comparison] > div').first();
    await expect(currentRecordCard).toContainText('Identified by you');
    await expect(currentRecordCard).not.toContainText('Small Birds');
    await expect(currentRecordCard).not.toContainText('%');

    // Closing collapses back to the idle row cleanly.
    await page.locator('[data-second-opinion-close]').click();
    await expect(trigger).toBeVisible();
});

test('guests never see the second-opinion control on a record', async ({ page }) => {
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), (route) => route.fulfill({ json: {} }));
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/browser-tests/record-layout.html?guest=true&secondaryModel=convnext_large_inat21');
    await expect(page.getByRole('heading', { name: 'Eurasian Magpie', exact: true })).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-second-opinion-section]')).toHaveCount(0);
});

for (const activeModel of ['small_birds', 'unset'] as const) {
    test(`older captures classified by model X can still be checked with model X when active_model_id is ${activeModel}`, async ({ page }) => {
        await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => route.abort());
        await page.route((url) => url.pathname.startsWith('/api/'), (route) => route.fulfill({ json: {} }));
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.goto(
            `/browser-tests/record-layout.html?secondaryModel=convnext_large_inat21&detectionModel=convnext_large_inat21&activeModel=${activeModel}`
        );
        await expect(page.getByRole('heading', { name: 'Eurasian Magpie', exact: true })).toBeVisible({ timeout: 15_000 });
        const trigger = page.locator('[data-second-opinion-trigger]');
        await expect(trigger).toBeVisible();
        await expect(trigger).toContainText('Check with ConvNeXt Large');
    });
}
