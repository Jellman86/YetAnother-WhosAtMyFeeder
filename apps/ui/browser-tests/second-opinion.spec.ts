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
    await expect(saveBar(page)).toBeVisible();
    await saveButton(page).click();

    await expect.poll(() => harness.writes.length).toBe(1);
    expect(harness.writes[0].secondary_model_id).toBe('convnext_large_inat21');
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

test('Record second-opinion flow compares candidates and applies a suggestion with one click', async ({ page }) => {
    const patchPayloads: Array<Record<string, unknown>> = [];
    let releaseSecondOpinion!: () => void;
    const secondOpinionGate = new Promise<void>((resolve) => {
        releaseSecondOpinion = resolve;
    });

    await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' });
    await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        const path = url.pathname;

        if (path === '/api/events/record-layout-long/second-opinion' && request.method() === 'POST') {
            await secondOpinionGate;
            return route.fulfill({
                json: {
                    event_id: 'record-layout-long',
                    model_id: 'convnext_large_inat21',
                    model_name: 'ConvNeXt Large (High Accuracy)',
                    runtime: 'onnxruntime',
                    provider: 'cpu',
                    latency_ms: 148,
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

    const trigger = page.locator('[data-second-opinion-trigger]');
    await expect(trigger).toBeVisible({ timeout: 15_000 });
    await expect(trigger).toContainText('Check with Birds and wildlife, high accuracy');

    await trigger.click();
    await expect(page.locator('[data-second-opinion-loading]')).toBeVisible();
    await expect(page.locator('[data-second-opinion-loading]')).toContainText('Loading Birds and wildlife, high accuracy');

    releaseSecondOpinion();

    const resultPanel = page.locator('[data-second-opinion-result="differs"]');
    await expect(resultPanel).toBeVisible();
    await expect(resultPanel.locator('[data-status-chip="info"]')).toContainText('suggests a different species');
    await expect(resultPanel.locator('[data-second-opinion-candidate="Corvus corone"]')).toContainText('Carrion Crow');
    await expect(resultPanel.locator('[data-second-opinion-candidate="Corvus corone"]')).toContainText('93%');

    // Only the non-matching candidate offers a one-click Use button.
    const useButton = resultPanel.locator('[data-second-opinion-use="Corvus corone"]');
    await expect(useButton).toBeVisible();
    await expect(useButton).toContainText('Use Carrion Crow');
    await expect(resultPanel.locator('[data-second-opinion-use="Pica pica"]')).toHaveCount(0);

    await useButton.click();

    await expect.poll(() => patchPayloads.length).toBe(1);
    expect(patchPayloads[0].display_name).toBe('Corvus corone');
    await expect(page.getByRole('heading', { name: 'Carrion Crow', exact: true })).toBeVisible();
    // Once applied, the top candidate now matches the record.
    await expect(page.locator('[data-second-opinion-result="agrees"]')).toBeVisible();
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
        await expect(trigger).toContainText('Check with Birds and wildlife, high accuracy');
    });
}
