import { expect, test, type Locator, type Page } from '@playwright/test';

// The Garden walkthrough opened from the Dashboard's "Needs your call": one layout that holds still
// while its readings land, with the queue's controls pinned under both columns.
// Set UI_SHOTS to a directory to keep review screenshots of the walkthrough.
const environment = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};

const IDENTIFICATION = {
    country: 'GBR', catalogue_ready: true, busy: false, error: null,
    models: [
        { variant: '4.0.3a', installed: true, size_bytes: 223998782 },
        { variant: '4.0.3b', installed: true, size_bytes: 223999179 }
    ],
    preferred_provider: 'cpu', last_execution: null, saved_crops: null, automatic_message: '',
    llm_ready: true, llm_label: 'openrouter · google/gemini-2.5-flash'
};

const SPECIES = [
    { species_id: 11, name: 'Domestic Goat', scientific_name: 'Capra hircus' },
    { species_id: 12, name: 'Mountain Goat', scientific_name: 'Oreamnos americanus' },
    { species_id: 13, name: 'Siberian Ibex', scientific_name: 'Capra sibirica' },
    { species_id: 14, name: 'Alpine Ibex', scientific_name: 'Capra ibex' },
    { species_id: 15, name: 'West Caucasian Tur', scientific_name: 'Capra caucasica' }
];

const PHOTO = `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="#6b7f4e"/><rect y="430" width="1280" height="290" fill="#8a7a55"/><ellipse cx="640" cy="430" rx="170" ry="100" fill="#d8cdb8"/><circle cx="820" cy="340" r="60" fill="#d8cdb8"/></svg>`;

function waiting(id: string, capture: Record<string, unknown> = {}, captureCount = 1) {
    return {
        id, kind: 'visit', start_time: '2026-11-02T11:16:00Z', end_time: '2026-11-02T11:16:00Z', capture_count: captureCount,
        representative: {
            id, camera: 'greenhousecam', frigate_label: 'animal', observed_at: '2026-11-02T11:16:00Z', status: 'pending', reviewed_at: null,
            snapshot_url: `/api/garden/${id}/snapshot`, crop_url: `/api/garden/${id}/crop`, crop: null, identification: null, owner_identification: null,
            domestic_route: null, scientific_name: null, source_kind: 'frigate_event', motion_source: null,
            automatic_check: {
                outcome: 'animal', checked_at: '2026-11-02T11:16:05Z', policy_version: 1, decision_reason: 'crop_too_small', domestic_candidate: null,
                naming_score: null, naming_threshold: null, execution: null, image_sha256: 'a'.repeat(64), variant: '4.0.3a',
                model_sha256: 'b'.repeat(64), package_sha256: 'c'.repeat(64),
                mass: { animal: 0.9, bird: 0, human: 0, non_animal: 0.05, other: 0.05 }, box_xywh: null, devices: ['CPU']
            },
            automatic_check_overridden: false, review_token: `token-${id}`, clip_event: `event-${id}`, photo_kept: false, clip_kept: false,
            ...capture
        }
    };
}

const suggestedFox = {
    status: 'confirmed', scientific_name: 'Vulpes vulpes', automatic_check: null,
    identification: {
        outcome: 'suggestion', review: 'pending', automatic: false, name: 'Red Fox', rank: 'species', score: 0.62, variant: '4.0.3b',
        devices: ['CPU'], country: 'GBR', input_kind: 'whole_image', identified_at: '2026-11-02T11:17:00Z', crop: null
    }
};

interface Served {
    decisions: string[];
    /** Lets Garden's model status answer; until then the panel that depends on it is still waiting. */
    releaseModels: () => void;
}

async function openQueue(page: Page, visits: ReturnType<typeof waiting>[], options: { holdModels?: boolean } = {}): Promise<Served> {
    const decisions: string[] = [];
    let releaseModels = (): void => {};
    const modelsReleased = options.holdModels ? new Promise<void>((resolve) => { releaseModels = resolve; }) : Promise.resolve();
    await page.route('https://fonts.googleapis.com/**', (route) => route.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', (route) => route.abort());
    await page.route((url) => url.pathname.startsWith('/api/'), async (route) => {
        const url = new URL(route.request().url());
        const method = route.request().method();
        const id = url.pathname.split('/')[3];
        if (/\/(snapshot|crop)$/.test(url.pathname)) return route.fulfill({ contentType: 'image/svg+xml', body: PHOTO });
        if (url.pathname === '/api/garden/visits') return route.fulfill({ json: { visits, total: visits.length, capture_total: visits.length, awaiting_check: 0, limit: 24, offset: 0 } });
        if (url.pathname === '/api/garden/species') return route.fulfill({ json: SPECIES });
        if (url.pathname === '/api/garden/identification') {
            await modelsReleased;
            return route.fulfill({ json: IDENTIFICATION });
        }
        if (url.pathname.endsWith('/second-opinion')) {
            return route.fulfill({ json: {
                capture_id: id, source: 'ai', model_label: 'openrouter · google/gemini-2.5-flash', devices: [], latency_ms: 2400,
                summary: 'Pale coat, upright ears and a short raised tail point to a domestic goat rather than a deer.',
                candidates: [
                    { name: 'Domestic Goat', scientific_name: 'Capra hircus', species_id: 11, score: 0.81, rank: 'species' },
                    { name: 'Feral goat', scientific_name: null, species_id: null, score: 0.12, rank: null }
                ]
            } });
        }
        if (method !== 'GET' && url.pathname.startsWith('/api/garden/')) {
            decisions.push(`${method} ${url.pathname.replace('/api/garden/', '')} ${JSON.stringify(route.request().postDataJSON())}`);
            return route.fulfill({ json: visits.find((visit) => visit.id === id)?.representative ?? {} });
        }
        if (url.pathname === '/api/events/review-queue') return route.fulfill({ json: { items: [], total: 0 } });
        if (url.pathname === '/api/events') return route.fulfill({ json: [] });
        return route.fulfill({ status: 503, json: { detail: 'Supporting fixture reading unavailable.' } });
    });
    await page.goto('/browser-tests/dashboard-species-checks.html');
    await page.locator('[data-review-queue-garden-work-through]').click();
    await expect(page.locator('[data-garden-review-queue-modal]')).toBeVisible();
    return { decisions, releaseModels };
}

async function shot(page: Page, name: string): Promise<void> {
    if (environment.UI_SHOTS) await page.screenshot({ path: `${environment.UI_SHOTS}/${name}.png` });
}

async function box(locator: Locator): Promise<{ x: number; y: number; width: number; height: number }> {
    const found = await locator.boundingBox();
    if (!found) throw new Error('Nothing drawn for this locator');
    return found;
}

/** Boxes whose words or controls run past their own width. */
function sidewaysOverflow(modal: Locator): Promise<string[]> {
    return modal.evaluate((node) => [node, ...node.querySelectorAll('*')]
        .filter((element) => element.clientWidth > 0 && element.scrollWidth > element.clientWidth + 1
            && getComputedStyle(element).display !== 'inline' && !element.matches('.truncate, .sr-only')
            && !element.querySelector('[data-garden-review-queue-photo]'))
        .map((element) => `${element.tagName} ${element.textContent?.trim().slice(0, 60)}`));
}

test('the walkthrough holds still while its model status, a search and a second opinion land', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    const served = await openQueue(page, [waiting('goat-1'), waiting('fox-1', suggestedFox, 3), waiting('goat-2')], { holdModels: true });
    const modal = page.locator('[data-garden-review-queue-modal]');
    const search = modal.getByRole('textbox', { name: 'Search animal species' });
    await expect(search).toBeEnabled();
    await shot(page, 'desktop-loading');
    const dialogBefore = await box(modal);
    const searchBefore = await box(search);
    const skipBefore = await box(modal.locator('[data-garden-review-queue-skip]'));

    served.releaseModels();
    const askAi = modal.locator('[data-garden-second-opinion-ai]');
    await expect(askAi).toBeVisible();
    await shot(page, 'desktop-idle');
    expect(await box(modal)).toEqual(dialogBefore);
    expect(await box(search)).toEqual(searchBefore);

    await askAi.click();
    await expect(modal.locator('[data-garden-second-opinion-summary]')).toContainText('domestic goat');
    await shot(page, 'desktop-second-opinion');
    expect(await box(modal)).toEqual(dialogBefore);

    await search.fill('goat');
    await expect(modal.getByRole('button', { name: 'Domestic Goat Capra hircus' })).toBeVisible();
    await shot(page, 'desktop-search');
    expect(await box(modal)).toEqual(dialogBefore);
    expect(await box(modal.locator('[data-garden-review-queue-skip]'))).toEqual(skipBefore);
});

test('a picked species is saved from its own button, and the walkthrough counts it to the end', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    const { decisions } = await openQueue(page, [waiting('goat-1'), waiting('fox-1', suggestedFox, 3), waiting('goat-2')]);
    const modal = page.locator('[data-garden-review-queue-modal]');
    const picker = modal.locator('[data-garden-species-picker]');
    const position = modal.locator('[data-garden-review-queue-position]');
    await expect(position).toHaveText('1 of 3');

    const { height } = await box(modal);
    // Nothing to save yet, so no button claims otherwise.
    await expect(picker.locator('button[type="submit"]')).toHaveCount(0);
    await picker.getByRole('textbox').fill('goat');
    await picker.getByRole('button', { name: 'Domestic Goat Capra hircus' }).click();
    const save = picker.getByRole('button', { name: 'Confirm & save species' });
    await expect(save).toBeFocused();
    await shot(page, 'desktop-chosen');
    await save.click();

    await expect(position).toHaveText('2 of 3');
    await expect(modal.locator('[data-garden-review-queue-reason]')).toBeFocused();
    await expect(modal.getByRole('heading', { name: 'Red Fox' })).toBeVisible();
    // A longer caption (a scientific name, a score, the visit's captures) keeps the same frame.
    expect((await box(modal)).height).toBe(height);
    // Said in the header: a toast would sit over the controls pinned under the capture.
    await expect(modal.locator('[data-garden-review-queue-decision]')).toHaveText('Confirmed and named as Domestic Goat.');
    await expect(page.locator('[data-toast]')).toHaveCount(0);
    // Presence is already settled for this one, so only the name is asked for.
    await expect(modal.locator('[data-garden-review-queue-confirm-unnamed]')).toHaveCount(0);
    await shot(page, 'desktop-suggested');
    await modal.locator('[data-garden-review-queue-accept]').click();

    await expect(position).toHaveText('3 of 3');
    await modal.locator('[data-garden-review-queue-skip]').click();
    const done = modal.locator('[data-garden-review-queue-done]');
    await expect(done.getByRole('heading', { name: 'Queue worked through' })).toBeVisible();
    await expect(done).toContainText('1 left for later. It stays in the queue.');
    await expect(position).toHaveText('2 decided, 1 skipped');
    await shot(page, 'desktop-done');
    expect(decisions).toEqual([
        'PUT goat-1/species {"species_id":11,"review_token":"token-goat-1"}',
        'POST fox-1/identification/accept null'
    ]);
});

test('a second opinion the catalogue does not know carries its name into the search', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    await openQueue(page, [waiting('goat-1')]);
    const modal = page.locator('[data-garden-review-queue-modal]');
    await modal.locator('[data-garden-second-opinion-ai]').click();
    await modal.getByRole('button', { name: 'Search catalogue' }).click();
    const search = modal.getByRole('textbox', { name: 'Search animal species' });
    await expect(search).toHaveValue('Feral goat');
    await expect(search).toBeFocused();
});

for (const { width, height, theme } of [{ width: 320, height: 640, theme: 'light' }, { width: 390, height: 844, theme: 'dark' }, { width: 768, height: 1024, theme: 'light' }, { width: 1280, height: 600, theme: 'dark' }]) {
    test(`every decision stays on screen without sideways scrolling at ${width}x${height}`, async ({ page }) => {
        await page.setViewportSize({ width, height });
        await page.addInitScript((dark) => document.addEventListener('DOMContentLoaded', () => document.documentElement.classList.toggle('dark', dark)), theme === 'dark');
        await openQueue(page, [waiting('fox-1', { ...suggestedFox, status: 'pending', automatic_check_overridden: true }, 3)]);
        const modal = page.locator('[data-garden-review-queue-modal]');
        await expect(modal.locator('[data-garden-second-opinion-ai]')).toBeVisible();
        await shot(page, `size-${width}x${height}`);
        for (const hook of ['confirm-unnamed', 'dismiss', 'skip']) {
            await expect(modal.locator(`[data-garden-review-queue-${hook}]`)).toBeInViewport({ ratio: 1 });
        }
        expect(await sidewaysOverflow(modal)).toEqual([]);
    });
}

for (const language of ['de', 'es', 'fr', 'it', 'ja', 'pt', 'ru', 'zh']) {
    test(`every control keeps its words inside it in ${language}`, async ({ page }) => {
        await page.addInitScript((value) => localStorage.setItem('preferred-language', value), language);
        await page.setViewportSize({ width: 1280, height: 860 });
        await openQueue(page, [waiting('fox-1', { ...suggestedFox, status: 'pending', automatic_check_overridden: true }, 3)]);
        const modal = page.locator('[data-garden-review-queue-modal]');
        await expect(modal.locator('[data-garden-second-opinion-ai]')).toBeVisible();
        for (const width of [1280, 768, 320]) {
            await page.setViewportSize({ width, height: 860 });
            await shot(page, `${language}-${width}`);
            expect(await sidewaysOverflow(modal), `${width}px`).toEqual([]);
        }
    });
}

test('the full record opens from beside its capture and closes back to the same place', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    await openQueue(page, [waiting('goat-1'), waiting('goat-2')]);
    const modal = page.locator('[data-garden-review-queue-modal]');
    await modal.locator('[data-garden-review-queue-skip]').click();
    await modal.locator('[data-garden-review-queue-open-record]').click();
    const record = page.locator('[data-garden-capture-modal]');
    await expect(record.locator('[data-garden-second-opinion]')).toBeVisible();
    await record.locator('[data-garden-pick-species]').first().click();
    await expect(record.locator('[data-garden-species-picker]').getByRole('button', { name: 'Confirm & save species' })).toBeDisabled();
    await record.locator('[data-garden-second-opinion]').scrollIntoViewIfNeeded();
    await shot(page, 'record');
    await record.locator('[data-garden-capture-close]').click();
    await expect(record).toHaveCount(0);
    await expect(modal).toBeVisible();
    await expect(modal.locator('[data-garden-review-queue-position]')).toHaveText('2 of 2');
});

test('a decision the server refuses says so beside the controls and keeps the capture', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openQueue(page, [waiting('goat-1'), waiting('goat-2')]);
    await page.route('**/api/garden/goat-1/dismiss**', (route) => route.fulfill({ status: 409, json: { detail: 'This capture changed. Refresh it before deciding.' } }));
    const modal = page.locator('[data-garden-review-queue-modal]');
    await modal.locator('[data-garden-review-queue-dismiss]').click();
    await expect(modal.getByRole('alert')).toHaveText('This capture changed. Refresh it before deciding.');
    await expect(modal.getByRole('alert')).toBeInViewport({ ratio: 1 });
    await expect(modal.locator('[data-garden-review-queue-position]')).toHaveText('1 of 2');
    await expect(modal.locator('[data-garden-review-queue-dismiss]')).toBeEnabled();
    await shot(page, 'refused');
});
