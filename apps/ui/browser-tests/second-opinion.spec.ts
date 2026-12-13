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
